import { useEffect, useState } from "react";
import { api } from "./api";
import { Notice } from "./ui";

const SHARING_PATH = "/platform/me/socratic-sharing";

export default function StudentSharingSettings() {
  const [allowed, setAllowed] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api(SHARING_PATH)
      .then(preference => { if (active) setAllowed(preference.allowed); })
      .catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, []);

  async function updateSharing() {
    setSaving(true);
    setError("");
    try {
      const preference = await api(SHARING_PATH, { method: "PUT", body: { allowed: !allowed } });
      setAllowed(preference.allowed);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  }

  return <section className="panel" aria-labelledby="sharing-settings-title">
    <h1 id="sharing-settings-title">Sharing settings</h1>
    <p>When future sharing is on, our team can use chats, learning summaries, and step difficulty ratings from Socratic assignments you submit to improve the tutor.</p>
    <p>This setting applies to the assignments you submit from now on.</p>
    <Notice error={error} />
    {allowed === null ? !error && <p role="status">Loading your sharing preference…</p> : <>
      <p role="status">Future sharing is {allowed ? "on" : "off"}.</p>
      <button type="button" disabled={saving} onClick={updateSharing}>
        {allowed ? "Turn off future sharing" : "Allow future sharing"}
      </button>
    </>}
  </section>;
}
