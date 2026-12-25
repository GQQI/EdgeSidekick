export function readImageAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    if (!file.type.startsWith("image/")) {
      reject(new Error("not-image"));
      return;
    }
    if (file.size > 2.5 * 1024 * 1024) {
      reject(new Error("too-large"));
      return;
    }
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("read-fail"));
    reader.readAsDataURL(file);
  });
}

export function AgentAvatar({
  agent,
  size = 36,
  className = "social-avatar",
  shape = "circle",
}: {
  agent: { name: string; color: string; avatar?: string };
  size?: number;
  className?: string;
  shape?: "circle" | "rounded";
}) {
  const radius = shape === "rounded" ? Math.max(10, Math.round(size * 0.28)) : "50%";
  if (agent.avatar) {
    return (
      <img
        className={className}
        src={agent.avatar}
        alt={agent.name}
        style={{ width: size, height: size, borderRadius: radius, objectFit: "cover" }}
      />
    );
  }
  return (
    <span
      className={className}
      style={{ background: agent.color, width: size, height: size, borderRadius: radius }}
    >
      {agent.name.slice(0, 1)}
    </span>
  );
}

export function GroupAvatar({
  group,
  members,
  size = 44,
}: {
  group: { name: string; avatar?: string };
  members: { name: string; color: string; avatar?: string }[];
  size?: number;
}) {
  if (group.avatar) {
    return (
      <img
        className="social-avatar social-avatar-group-img"
        src={group.avatar}
        alt={group.name}
        style={{ width: size, height: size, borderRadius: 8, objectFit: "cover" }}
      />
    );
  }
  const cells = members.slice(0, 9);
  const n = Math.max(cells.length, 1);
  const cols = n <= 1 ? 1 : n <= 4 ? 2 : 3;
  const list = cells.length ? cells : [{ name: group.name, color: "#64748b" }];
  return (
    <span
      className="social-avatar-mosaic"
      style={{ width: size, height: size, gridTemplateColumns: "repeat(" + cols + ", 1fr)" }}
      aria-label={group.name}
    >
      {list.map((m, idx) =>
        m.avatar ? (
          <img key={idx} src={m.avatar} alt="" />
        ) : (
          <span key={idx} style={{ background: m.color || "#64748b" }}>
            {(m.name || "?").slice(0, 1)}
          </span>
        ),
      )}
    </span>
  );
}
