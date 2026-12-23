// SPDX-License-Identifier: AGPL-3.0-only
// The backups section of the Operations page: the list, a check that writes nothing, and the commands for the rest.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { backupCommands, listBackups, verifyBackup, verifyCommand, type BackupCheck, type Backups } from "./operations";
import { Answer, Command, type SectionProps } from "./operations-parts";
import { useLoad } from "./product-load";
import { Completed, Failed, Section } from "./product-ui";
import { formatBytes } from "./resources";

type CheckState = { name: string; busy: boolean; error: unknown; check: BackupCheck | null };

export function BackupsSection({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => listBackups(auth), [auth], onSessionLost);
  const [state, setState] = useState<CheckState | null>(null);
  const check = async (name: string): Promise<void> => {
    setState({ name, busy: true, error: null, check: null });
    try {
      setState({ name, busy: false, error: null, check: await verifyBackup(auth, name) });
    } catch (error) {
      setState({ name, busy: false, error, check: null });
    }
  };
  return <Section title={t("ops.backups")} testId="ops-backups">
    <Answer loaded={loaded}>{(backups) => <>
      <BackupList backups={backups} busy={state?.busy ? state.name : null} onCheck={(name) => void check(name)} />
      {state && Boolean(state.error) && <Failed error={state.error} onRetry={() => void check(state.name)} />}
      {state?.check && <CheckResult check={state.check} directory={backups.directory} />}
      <CreateHelp directory={backups.directory} />
    </>}</Answer>
  </Section>;
}

function CheckResult({ check, directory }: { check: BackupCheck; directory: string }): ReactElement {
  const t = useT();
  if (check.content_checked) return <Completed message={t("ops.backups.verified", { name: check.name })} />;
  return <><p role="status">{t("ops.backups.frame", { name: check.name })}</p><Command lines={[verifyCommand(directory, check.name)]} /></>;
}

export function BackupList({ backups, busy, onCheck }: { backups: Backups; busy: string | null; onCheck: (name: string) => void }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const { sets, unfinished } = backups.listing;
  return <>
    <div className="control-row"><span>{t("ops.logs.directory")}</span><span className="ops-path">{backups.directory}</span></div>
    {sets.length === 0 ? <p className="product-empty">{t("ops.backups.none")}</p>
      : <div className="control-table-wrap" tabIndex={0}><table className="control-table"><thead><tr><th>{t("ops.backups.name")}</th><th>{t("ops.backups.kind")}</th><th>{t("ops.backups.size")}</th><th>{t("ops.backups.date")}</th><th /></tr></thead>
        <tbody>{sets.map((row) => <tr key={row.name}><td>{row.name}</td><td>{row.kind === "ENCRYPTED" ? t("ops.backups.encrypted") : t("ops.backups.plain")}</td><td>{formatBytes(row.bytes)}</td><td>{formatDate(row.modified_at)}</td>
          <td><button className="control-button" type="button" disabled={busy !== null} onClick={() => onCheck(row.name)}>{busy === row.name ? t("ops.backups.verifying") : t("ops.backups.verify", { name: row.name })}</button></td></tr>)}</tbody></table></div>}
    {unfinished.length > 0 && <p className="res-unknown-note">{t("ops.backups.unfinished", { names: unfinished.join(", ") })}</p>}
  </>;
}

export function CreateHelp({ directory }: { directory: string }): ReactElement {
  const t = useT();
  const [encrypted, setEncrypted] = useState(true);
  return <>
    <h3>{t("ops.backups.create")}</h3>
    <p className="control-muted">{t("ops.backups.why")}</p>
    <label className="ops-check"><input type="checkbox" name="backup-encrypt" checked={encrypted} onChange={(event) => setEncrypted(event.target.checked)} /> {t("ops.backups.encryptChoice")}</label>
    <Command lines={backupCommands(directory, encrypted, new Date())} />
    {encrypted && <p className="control-muted">{t("ops.backups.custody")}</p>}
  </>;
}
