/** Assemble SocialSendHost for createSocialSend from SocialShell state. */
import type { SocialSendHost } from "./shellSendTypes";

export type SocialSendHostParts = SocialSendHost;

/** Identity builder — keeps host wiring out of SocialShell body. */
export function buildSocialSendHost(parts: SocialSendHostParts): SocialSendHost {
  return parts;
}
