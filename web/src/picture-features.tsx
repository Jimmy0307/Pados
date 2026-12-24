// SPDX-License-Identifier: AGPL-3.0-only
// What works with pictures and model downloads on this computer, and in plain words why the rest does not.
import type { ReactElement } from "react";
import { reasonKey } from "./chat-view";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { FEATURES, pictureFeatures, type Feature, type Features } from "./pictures-api";
import { useLoad } from "./product-load";
import { Failed, Loading, Section } from "./product-ui";

/** ``version`` changes when the models were looked for again. */
export function PictureFeatures({ auth, version }: { auth: ControlAuth; version: unknown }): ReactElement {
  const t = useT();
  const found = useLoad(() => pictureFeatures(auth), [auth, version]);
  return <Section title={t("feature.title")} testId="picture-features">
    <p className="control-muted">{t("feature.detail")}</p>
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <Failed error={found.error} onRetry={found.reload} />}
    {found.data?.features && <FeatureRows features={found.data.features} />}
  </Section>;
}

export function FeatureRows({ features }: { features: Features }): ReactElement {
  return <>{FEATURES.map((name) => <Row key={name} name={name} feature={features[name]} />)}</>;
}

function Row({ name, feature }: { name: (typeof FEATURES)[number]; feature: Feature }): ReactElement {
  const t = useT();
  const works = feature.state === "WORKS";
  return <div className="control-row product-row" data-testid={`feature-${name}`} data-state={feature.state}><div><strong>{t(`feature.${name}`)}</strong>
    {feature.code && <small>{t(reasonKey(feature.code))} <code>{feature.code}</code></small>}
    {feature.with.length > 0 && <small>{t(works ? "feature.with" : "feature.about", { names: feature.with })}</small>}
    {feature.folder && <small>{t("feature.folder")} <code>{feature.folder}</code></small>}</div>
    <span className={`control-status control-status-${works ? "ok" : "unknown"}`}>{t(works ? "feature.WORKS" : "feature.NOT_HERE")}</span></div>;
}
