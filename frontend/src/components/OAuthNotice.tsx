/** The result of a trip to Google, said in plain words.
 *
 * Google hands control back through a redirect, which is a URL and nothing
 * more. This turns that URL into one calm sentence: what happened, and — when
 * it didn't work — what to do about it. A failed sign-in is an ordinary event,
 * so it never gets an error page or a stack trace.
 *
 * The `reason` is a fixed vocabulary produced by the server. Anything the
 * server didn't produce falls back to the generic message rather than being
 * echoed to the screen, so a hand-edited URL cannot put text in front of a user.
 */

import { Check, X } from "lucide-react";

import { useI18n } from "../i18n";
import { Banner, IconButton } from "./ui";

export interface OAuthResult {
  status: string;
  reason: string | null;
}

/** Exactly the reasons the backend emits. Nothing else is displayed. */
const KNOWN_REASONS = new Set([
  "access_denied",
  "declined",
  "missing_code",
  "invalid_state",
  "state_used",
  "exchange_failed",
  "missing_scopes",
]);

export function OAuthNotice({
  result,
  onDismiss,
}: {
  result: OAuthResult;
  onDismiss?: () => void;
}) {
  const { t } = useI18n();
  const connected = result.status === "google";
  const declined = result.status === "declined";

  const headline = connected
    ? t("oauth.connected")
    : declined
      ? t("oauth.declined")
      : t("oauth.failed");

  const detail =
    connected
      ? t("oauth.connectedBody")
      : result.reason && KNOWN_REASONS.has(result.reason)
        ? t(`oauth.reasons.${result.reason}`)
        : null;

  return (
    <Banner
      tone={connected ? "accent" : declined ? "neutral" : "warn"}
      icon={connected ? <Check size={15} /> : undefined}
    >
      <span className="between-top wrap" style={{ width: "100%" }}>
        <span className="grow">
          <strong>{headline}</strong>
          {detail ? ` ${detail}` : null}
        </span>
        {onDismiss && (
          <IconButton label={t("common.close")} onClick={onDismiss}>
            <X size={15} />
          </IconButton>
        )}
      </span>
    </Banner>
  );
}
