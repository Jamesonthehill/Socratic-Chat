import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import unittest
from app.instructor import objective_extraction


def _model_response(payload):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])


def _objective(chunk_id="chunk-1"):
    return {
        "keywords": ["unit testing"], "objective": "Explain unit testing.",
        "prerequisites": [], "success_criteria": [], "common_misconceptions": [],
        "diagnostic_question": "What does a unit test verify?", "source_chunk_ids": [chunk_id],
        "confidence": 0.9, "evidence_type": "explicit",
    }

class ExtractionTests(unittest.TestCase):

    def test_keyword_suggestions_rank_repeated_concept_phrases(self) -> None:
        chunks = [
            {
                "text": (
                    "Unit testing isolates code dependencies. "
                    "Unit testing makes failures easier to diagnose."
                ),
            },
            {
                "text": (
                    "Integration testing checks services together. "
                    "Unit testing and integration testing serve different purposes."
                ),
            },
        ]

        keywords = objective_extraction.suggest_keywords(chunks)

        self.assertIn("unit testing", keywords)
        self.assertIn("integration testing", keywords)
        self.assertLessEqual(len(keywords), 12)

    def test_extraction_keeps_only_real_source_chunks_and_saves_drafts(self) -> None:
        chunks = [{
            "chunk_id": "chunk-1",
            "chunk_index": 0,
            "title": "testing.html",
            "text": "Students should distinguish public behavior from implementation details.",
            "metadata": {},
        }]
        model_payload = {
            "objectives": [{
                "keywords": ["public API", "test stability"],
                "objective": "Explain why tests should focus on public behavior.",
                "prerequisites": ["unit tests"],
                "success_criteria": ["Connects stability to public behavior"],
                "common_misconceptions": ["Every internal method needs a direct test"],
                "diagnostic_question": "Which test is likely to remain stable",
                "source_chunk_ids": ["chunk-1", "invented-chunk"],
                "confidence": 0.9,
                "evidence_type": "explicit",
            }],
        }
        response = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(model_payload)),
        )])
        with (
            patch("app.instructor.objective_extraction.db.get_document_chunks_for_objectives", return_value=chunks),
            patch("app.instructor.objective_extraction.settings.llm_client_config", return_value=(
                "Ollama", "ollama", "http://127.0.0.1:11434/v1", "qwen",
            )),
            patch("app.instructor.objective_extraction.chat_completion", new_callable=AsyncMock, return_value=response),
            patch("app.instructor.objective_extraction.db.replace_document_learning_objectives", return_value=1) as save,
        ):
            count = asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))

        self.assertEqual(count, 1)
        saved = save.call_args.args[2][0]
        self.assertEqual(saved["source_chunk_ids"], ["chunk-1"])
        self.assertEqual(saved["keywords"], ["public API", "test stability"])
        self.assertNotIn("title", saved)
        self.assertNotIn("starting_scenario", saved)
        self.assertEqual(saved["diagnostic_question"], "Which test is likely to remain stable?")

    def test_extraction_drops_objectives_without_valid_evidence(self) -> None:
        payload = {"objectives": [{
            "keywords": ["Unsupported idea"],
            "objective": "Explain an unsupported topic.",
            "prerequisites": [],
            "success_criteria": [],
            "common_misconceptions": [],
            "diagnostic_question": "What happens?",
            "source_chunk_ids": ["not-supplied"],
            "confidence": 1,
            "evidence_type": "inferred",
        }]}
        self.assertEqual(objective_extraction._validated_objectives(payload, {"chunk-1"}), [])

    def test_ollama_uses_a_larger_context_batch_and_smaller_output_budget(self) -> None:
        chunks = [
            {
                "chunk_id": f"chunk-{index}",
                "chunk_index": index,
                "title": "testing.html",
                "text": "A" * 10_000,
                "metadata": {},
            }
            for index in range(5)
        ]
        response = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps({"objectives": []})),
        )])
        with (
            patch("app.instructor.objective_extraction.db.get_document_chunks_for_objectives", return_value=chunks),
            patch("app.instructor.objective_extraction.settings.llm_client_config", return_value=(
                "Ollama", "ollama", "http://127.0.0.1:11434/v1", "qwen",
            )),
            patch(
                "app.instructor.objective_extraction.chat_completion",
                new_callable=AsyncMock,
                return_value=response,
            ) as completion,
            patch("app.instructor.objective_extraction.db.replace_document_learning_objectives", return_value=0),
        ):
            asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))

        self.assertEqual(completion.await_count, 1)
        request = completion.await_args.args[2]
        self.assertEqual(
            request["max_tokens"],
            objective_extraction.OLLAMA_OBJECTIVE_COMPLETION_TOKENS,
        )
        self.assertEqual(
            request["response_format"]["json_schema"]["schema"]["properties"]["objectives"]["maxItems"],
            objective_extraction.OLLAMA_OBJECTIVES_PER_BATCH,
        )
        self.assertLess(
            len(request["messages"][1]["content"]),
            len(chunks) * 11_000,
        )

    def test_extraction_retries_a_malformed_model_response(self) -> None:
        chunks = [{
            "chunk_id": "chunk-1",
            "chunk_index": 0,
            "title": "testing.html",
            "text": "Students should explain unit testing.",
            "metadata": {},
        }]
        valid_payload = {"objectives": [{
            "keywords": ["unit testing"],
            "objective": "Explain unit testing.",
            "prerequisites": [],
            "success_criteria": [],
            "common_misconceptions": [],
            "diagnostic_question": "What does a unit test verify?",
            "source_chunk_ids": ["chunk-1"],
            "confidence": 0.9,
            "evidence_type": "explicit",
        }]}
        malformed = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content='{"objectives":['),
        )])
        valid = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(valid_payload)),
        )])
        with (
            patch("app.instructor.objective_extraction.db.get_document_chunks_for_objectives", return_value=chunks),
            patch("app.instructor.objective_extraction.settings.llm_client_config", return_value=(
                "Groq", "key", "https://example.invalid", "openai/gpt-oss-120b",
            )),
            patch(
                "app.instructor.objective_extraction.chat_completion",
                new_callable=AsyncMock,
                side_effect=[malformed, valid],
            ) as completion,
            patch("app.instructor.objective_extraction.db.replace_document_learning_objectives", return_value=1),
        ):
            count = asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))

        self.assertEqual(count, 1)
        self.assertEqual(completion.await_count, 2)
        request = completion.await_args_list[0].args[2]
        self.assertEqual(request["max_completion_tokens"], objective_extraction.OBJECTIVE_COMPLETION_TOKENS)
        self.assertEqual(request["reasoning_effort"], "low")

    def test_extraction_saves_successful_batches_when_one_batch_fails(self) -> None:
        chunks = [
            {
                "chunk_id": "chunk-1",
                "chunk_index": 0,
                "title": "testing.html",
                "text": "A" * objective_extraction.MAX_BATCH_CHARS,
                "metadata": {},
            },
            {
                "chunk_id": "chunk-2",
                "chunk_index": 1,
                "title": "testing.html",
                "text": "Students should explain integration testing.",
                "metadata": {},
            },
        ]
        valid_payload = {"objectives": [{
            "keywords": ["unit testing"],
            "objective": "Explain unit testing.",
            "prerequisites": [],
            "success_criteria": [],
            "common_misconceptions": [],
            "diagnostic_question": "What does a unit test verify?",
            "source_chunk_ids": ["chunk-1"],
            "confidence": 0.9,
            "evidence_type": "explicit",
        }]}
        valid = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(valid_payload)),
        )])
        with (
            patch("app.instructor.objective_extraction.db.get_document_chunks_for_objectives", return_value=chunks),
            patch("app.instructor.objective_extraction.settings.llm_client_config", return_value=(
                "Groq", "key", "https://example.invalid", "model",
            )),
            patch(
                "app.instructor.objective_extraction.chat_completion",
                new_callable=AsyncMock,
                side_effect=[valid, ValueError("bad JSON"), ValueError("bad JSON")],
            ),
            patch("app.instructor.objective_extraction.db.replace_document_learning_objectives", return_value=1) as save,
        ):
            count = asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))

        self.assertEqual(count, 1)
        self.assertEqual(save.call_args.args[2][0]["source_chunk_ids"], ["chunk-1"])

    def test_near_duplicate_objectives_are_merged(self) -> None:
        first = {
            "keywords": ["code review"], "objective": "Explain the purpose of code review.",
            "prerequisites": [], "success_criteria": ["Names correctness"],
            "common_misconceptions": [],
            "diagnostic_question": "What should Sam inspect?", "source_chunk_ids": ["chunk-1"],
            "confidence": 0.9, "evidence_type": "explicit",
        }
        second = {
            **first,
            "source_chunk_ids": ["chunk-2"],
            "success_criteria": ["Names maintainability"],
            "confidence": 0.8,
        }
        merged = objective_extraction._merge_objectives([first, second])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source_chunk_ids"], ["chunk-1", "chunk-2"])
        self.assertEqual(merged[0]["success_criteria"], ["Names correctness", "Names maintainability"])


    def test_invalid_evidence_id_shapes_and_nontext_fields_do_not_abort_valid_objectives(self):
        valid = _objective()
        malformed = [
            {**valid, "source_chunk_ids": value} for value in (None, 12, "chunk-1", {"id": "chunk-1"})
        ]
        malformed.extend([{**valid, "objective": 42}, {**valid, "diagnostic_question": ["What?"]}])
        mixed_ids = {**valid, "source_chunk_ids": [None, {"id": "chunk-1"}, "chunk-1"]}
        accepted = objective_extraction._validated_objectives(
            {"objectives": [*malformed, mixed_ids]}, {"chunk-1"},
        )
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["source_chunk_ids"], ["chunk-1"])

    def test_valid_json_with_a_wrong_shape_is_retried_before_saving(self):
        chunks = [{"chunk_id": "chunk-1", "title": "testing.html", "text": "Explain unit testing."}]
        completion = AsyncMock(side_effect=[
            _model_response({"objectives": None}),
            _model_response({"objectives": [_objective()]}),
        ])
        with (
            patch.object(objective_extraction.db, "get_document_chunks_for_objectives", return_value=chunks),
            patch.object(objective_extraction.settings, "llm_client_config", return_value=("Groq", "test", "url", "model")),
            patch.object(objective_extraction, "chat_completion", completion),
            patch.object(objective_extraction.db, "replace_document_learning_objectives", return_value=1) as save,
        ):
            count = asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))
        self.assertEqual(count, 1)
        self.assertEqual(completion.await_count, 2)
        self.assertEqual(save.call_args.args[2][0]["source_chunk_ids"], ["chunk-1"])

    def test_malformed_later_batch_preserves_successful_earlier_objectives(self):
        chunks = [
            {"chunk_id": "chunk-1", "title": "testing.html", "text": "A" * objective_extraction.MAX_BATCH_CHARS},
            {"chunk_id": "chunk-2", "title": "testing.html", "text": "Explain integration testing."},
        ]
        completion = AsyncMock(side_effect=[
            _model_response({"objectives": [_objective()]}),
            _model_response({"objectives": None}),
            _model_response({"objectives": None}),
        ])
        with (
            patch.object(objective_extraction.db, "get_document_chunks_for_objectives", return_value=chunks),
            patch.object(objective_extraction.settings, "llm_client_config", return_value=("Groq", "test", "url", "model")),
            patch.object(objective_extraction, "chat_completion", completion),
            patch.object(objective_extraction.db, "replace_document_learning_objectives", return_value=1) as save,
        ):
            count = asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))
        self.assertEqual(count, 1)
        self.assertEqual(completion.await_count, 1 + objective_extraction.BATCH_ATTEMPTS)
        self.assertEqual(len(save.call_args.args[2]), 1)
        self.assertEqual(save.call_args.args[2][0]["source_chunk_ids"], ["chunk-1"])

    def test_total_shape_failure_never_replaces_existing_reviewed_or_draft_objectives(self):
        chunks = [{"chunk_id": "chunk-1", "title": "testing.html", "text": "Explain unit testing."}]
        completion = AsyncMock(return_value=_model_response({"objectives": None}))
        with (
            patch.object(objective_extraction.db, "get_document_chunks_for_objectives", return_value=chunks),
            patch.object(objective_extraction.settings, "llm_client_config", return_value=("Groq", "test", "url", "model")),
            patch.object(objective_extraction, "chat_completion", completion),
            patch.object(objective_extraction.db, "replace_document_learning_objectives") as save,
        ):
            with self.assertRaisesRegex(ValueError, "objectives array"):
                asyncio.run(objective_extraction.extract_and_save_learning_objectives("file-1", "course-1"))
        self.assertEqual(completion.await_count, objective_extraction.BATCH_ATTEMPTS)
        save.assert_not_called()


    def test_normalized_diagnostic_question_stays_within_its_schema_length(self):
        for question in ("x" * 300, "x" * 400, "x" * 299 + "!", "x" * 299 + "?"):
            with self.subTest(question_length=len(question), ending=question[-1]):
                accepted = objective_extraction._validated_objectives(
                    {"objectives": [{**_objective(), "diagnostic_question": question}]}, {"chunk-1"},
                )
                self.assertEqual(accepted[0]["diagnostic_question"], "x" * 299 + "?")
                self.assertEqual(len(accepted[0]["diagnostic_question"]), 300)
