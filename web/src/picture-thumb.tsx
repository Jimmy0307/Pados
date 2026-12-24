// SPDX-License-Identifier: AGPL-3.0-only
// One picture of a conversation, small, with what is known about it. A picture that a model made always says so.
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useLoad } from "./product-load";
import { Loading } from "./product-ui";
import { pictureData, pictureTokens, type ChatPicture } from "./pictures-api";

export type ShownPicture = Pick<ChatPicture, "id" | "name" | "width" | "height"> & { origin?: ChatPicture["origin"]; made_by?: ChatPicture["made_by"] };

export function PictureThumb({ auth, picture, children }: { auth: ControlAuth; picture: ShownPicture; children?: ReactNode }): ReactElement {
  const t = useT();
  const file = useLoad(() => pictureData(auth, picture.id), [auth, picture.id]);
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!file.data) return;
    const made = URL.createObjectURL(new Blob([file.data.data], { type: file.data.mediaType }));
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file.data]);
  const broken = failed || Boolean(file.error);
  return <figure className="chat-picture" data-testid={`picture-${picture.id}`}>
    {broken ? <p className="control-muted" role="alert">{t("viewer.image.failed")}</p> : url ? <img src={url} alt={picture.name} onError={() => setFailed(true)} /> : <Loading />}
    <figcaption><span>{picture.name}</span>
      <small className="control-muted">{t("picture.size", { width: picture.width, height: picture.height, tokens: pictureTokens(picture.width, picture.height) })}</small>
      {picture.made_by && <small className="product-badge" data-testid="made-by-model" title={picture.made_by.prompt}>{t("picture.madeBy", { model: picture.made_by.model })}</small>}
      {children}</figcaption>
  </figure>;
}
