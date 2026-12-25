type Props = {
  size?: number;
  className?: string;
};

/** Robot mark — friendly robot head, used beside the wordmark. */
export function BrandMark({ size = 32, className = "" }: Props) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      className={`brand-icon ${className}`.trim()}
      aria-hidden
    >
      {/* antenna */}
      <line x1="32" y1="8" x2="32" y2="15" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="32" cy="6" r="2.6" fill="currentColor" />

      {/* head / body */}
      <rect x="15" y="15" width="34" height="30" rx="9" fill="currentColor" />

      {/* face screen */}
      <rect x="20" y="21" width="24" height="13" rx="4.5" fill="rgba(255,255,255,0.92)" />

      {/* eyes */}
      <circle cx="27" cy="27.5" r="2.3" fill="#17336b" />
      <circle cx="37" cy="27.5" r="2.3" fill="#17336b" />

      {/* mouth */}
      <path d="M26 30.5c2.2 1.8 9.8 1.8 12 0" stroke="#17336b" strokeWidth="1.8" strokeLinecap="round" />

      {/* arms */}
      <path d="M15 30c-4.5 1.5-6.5 7-4.5 11" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" />
      <path d="M49 28c4-1 8 2 9 6.5" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" />

      {/* legs */}
      <path d="M24 45v7M40 45v7" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" />
      <circle cx="24" cy="54" r="2.4" fill="currentColor" />
      <circle cx="40" cy="54" r="2.4" fill="currentColor" />
    </svg>
  );
}
