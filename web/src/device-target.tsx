// SPDX-License-Identifier: AGPL-3.0-only
// On a goal: where the model steps of this project run, and what is on a device right now. Shown only if a device may
// work for the project.
import { useEffect, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { listDevices, mayWorkFor, ruleFrom, ruleValue, setTargetRule } from "./devices-api";
import { WorkList } from "./devices-page";
import { useT } from "./i18n";
import { useLoad } from "./product-load";
import { Failed, Section } from "./product-ui";
import { useAction } from "./work-ui";

const REFRESH_MS = 5_000;
type DeviceTargetProps = { auth: ControlAuth; projectId: string; onSessionLost?: (error: unknown) => void };

export function DeviceTarget({ auth, projectId, onSessionLost }: DeviceTargetProps): ReactElement | null {
  const t = useT();
  const found = useLoad(() => listDevices(auth, projectId), [auth, projectId], onSessionLost, { keep: true });
  const action = useAction(onSessionLost);
  const { reload } = found;
  // The goal page must stay usable whatever this optional part gets back.
  const usable = found.data?.devices?.filter((device) => mayWorkFor(device, projectId)) ?? [];
  const open = found.data?.work?.filter((item) => item.can_cancel) ?? [];
  const following = usable.length > 0;
  useEffect(() => {
    if (!following) return undefined;
    const timer = window.setInterval(reload, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [following, reload]);
  if (!found.data || (!following && open.length === 0)) return null;
  const choose = (value: string): void => {
    const rule = ruleFrom(value);
    void action.run(async () => { await setTargetRule(auth, projectId, rule.mode, rule.node_id); reload(); });
  };
  return <Section title={t("compute.target")} testId="device-target">
    <label>{t("compute.target.label")}<select className="control-input" name="device-target" disabled={action.busy} value={ruleValue(found.data.rule)} onChange={(event) => choose(event.target.value)}>
      <option value="LOCAL_FIRST">{t("compute.target.LOCAL_FIRST")}</option><option value="LOCAL_ONLY">{t("compute.target.LOCAL_ONLY")}</option>
      <option value="DEVICE_FIRST">{t("compute.target.DEVICE_FIRST")}</option>
      {usable.map((device) => <option key={device.node_id} value={`DEVICE_ONLY:${device.node_id}`}>{t("compute.target.DEVICE_ONLY", { name: device.name ?? device.node_id })}</option>)}
    </select></label>
    <p className="control-muted">{t("compute.target.help")}</p>
    {Boolean(action.error) && <Failed error={action.error} />}
    {open.length > 0 && <WorkList work={open} waitSeconds={found.data.wait_seconds} auth={auth} onChanged={reload} onSessionLost={onSessionLost} />}
  </Section>;
}
