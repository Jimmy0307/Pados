// SPDX-License-Identifier: AGPL-3.0-only
// What a person adds to memory: a note (or the replacement of a memory in force) and a proposed decision. Both are
// proposals; nothing written here reaches a worker before it is confirmed.
import { useState, type FormEvent, type ReactElement } from "react";
import { useT } from "./i18n";
import { addNote, proposeDecision, type MemoryKind } from "./memory-api";
import { Completed, Section } from "./product-ui";
import { requestKey } from "./request-key";
import { Field, useAction, WorkFailed, type Access } from "./work-ui";

export type Replacing = { id: string; title: string; text: string };
const KINDS: readonly MemoryKind[] = ["semantic", "procedural", "episodic"];

type NoteFormProps = Access & { projectId: string; replacing: Replacing | null; onStop: () => void; onSaved: (memoryId: string) => void };

/** Remounted (by key) when the memory it replaces changes, so it starts from that text. */
export function NoteForm({ auth, onSessionLost, projectId, replacing, onStop, onSaved }: NoteFormProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [title, setTitle] = useState(replacing?.title ?? "");
  const [text, setText] = useState(replacing?.text ?? "");
  const [kind, setKind] = useState<MemoryKind>("semantic");
  const [saved, setSaved] = useState(false);
  const [key] = useState(() => requestKey("web-memory"));
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    const note = { title: title.trim(), text: text.trim(), kind, replaces: replacing?.id ?? null };
    setSaved(false);
    void action.run(async () => {
      const made = await addNote(auth, projectId, note, key.of(note));
      key.settle(); setTitle(""); setText(""); setSaved(true); onSaved(made.memory_id);
    });
  };
  return <Section title={t("memory.note")} testId="memory-note">
    <form className="control-form work-form" onSubmit={submit}>
      {replacing && <p className="work-note">{t("memory.note.replacing", { title: replacing.title })} <button className="link-button" type="button" onClick={onStop}>{t("memory.note.stop")}</button></p>}
      <Field label={t("memory.note.title")} name="memory-title" value={title} onChange={setTitle} maxLength={300} />
      <Field label={t("memory.note.text")} name="memory-text" value={text} onChange={setText} rows={5} />
      <label className="work-field">{t("memory.note.kind")}<select className="control-input" name="memory-kind" value={kind} onChange={(event) => setKind(KINDS.find((item) => item === event.target.value) ?? "semantic")}>
        {KINDS.map((item) => <option key={item} value={item}>{t(`memory.note.kind.${item}`)}</option>)}</select></label>
      {Boolean(action.error) && <WorkFailed error={action.error} />}
      {saved && <Completed message={t("memory.note.saved")} />}
      <button className="control-button product-primary" type="submit" disabled={action.busy || !title.trim() || !text.trim()}>{t("memory.note.save")}</button>
    </form>
  </Section>;
}

export function DecisionForm({ auth, onSessionLost, projectId, onSaved }: Access & { projectId: string; onSaved: () => void }): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [question, setQuestion] = useState("");
  const [decision, setDecision] = useState("");
  const [reason, setReason] = useState("");
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    void action.run(async () => {
      await proposeDecision(auth, projectId, { question: question.trim(), decision: decision.trim(), reason: reason.trim() });
      setQuestion(""); setDecision(""); setReason(""); onSaved();
    });
  };
  return <Section title={t("memory.decide")} testId="memory-decide">
    <form className="control-form work-form" onSubmit={submit}>
      <Field label={t("memory.decide.question")} name="decision-question" value={question} onChange={setQuestion} maxLength={300} />
      <Field label={t("memory.decide.decision")} name="decision-text" value={decision} onChange={setDecision} rows={3} />
      <Field label={t("memory.decide.reason")} name="decision-reason" value={reason} onChange={setReason} rows={2} />
      {Boolean(action.error) && <WorkFailed error={action.error} />}
      <button className="control-button" type="submit" disabled={action.busy || !question.trim() || !decision.trim() || !reason.trim()}>{t("memory.decide.save")}</button>
    </form>
  </Section>;
}
