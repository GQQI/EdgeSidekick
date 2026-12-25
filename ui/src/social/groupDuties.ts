import type { GroupDuties, SocialStore } from "./types";

export function defaultGroupDuties(memberIds: string[]): GroupDuties | undefined {
  const ids = memberIds.map((id) => id.trim()).filter(Boolean);
  if (!ids.length) return undefined;
  return {
    propose: ids[0],
    build: ids[Math.min(1, ids.length - 1)],
    accept: ids[Math.min(2, ids.length - 1)],
  };
}

export function resolveGroupDuties(duties: GroupDuties | undefined, memberIds: string[]): GroupDuties | undefined {
  if (duties) return duties;
  return defaultGroupDuties(memberIds);
}

export function formatGroupDuties(store: SocialStore, duties: GroupDuties | undefined): string {
  if (!duties) return "";
  const nameOf = (id?: string) => store.agents.find((agent) => agent.id === id)?.name || "";
  const propose = nameOf(duties.propose);
  const build = nameOf(duties.build);
  const accept = nameOf(duties.accept);
  const bits = [
    propose ? `出主意 ${propose}` : "",
    build ? `改文件 ${build}` : "",
    accept ? `验收 ${accept}` : "",
  ].filter(Boolean);
  return bits.length ? `常设分工: ${bits.join("，")}。` : "";
}

/** Roles the group already has. Injected into the live group prompt, not only a private chat opened from the group. */
export function standingGroupCue(store: SocialStore, groupId: string | undefined): string {
  if (!groupId) return "";
  const group = store.groups.find((item) => item.id === groupId);
  if (!group) return "";
  const dutyLine = formatGroupDuties(store, resolveGroupDuties(group.duties, group.memberIds));
  if (!dutyLine) return "";
  return `${dutyLine}\n用户要接着上次或上周的结论时，按这个分工、未完成事项和已有结论继续，不要重新分派一轮新人。`;
}
