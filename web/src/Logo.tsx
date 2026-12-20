/** Cloud Lens mark: a lens ring over a cloud outline. Decorative; the name is always shown beside it. */
export function Logo({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="8" fill="#0369A1" />
      <path
        d="M10.5 21.5h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 9.6 15.2a3.2 3.2 0 0 0 .9 6.3Z"
        fill="none"
        stroke="#E0F2FE"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
      <circle cx="17" cy="17" r="3.6" fill="none" stroke="#FFFFFF" strokeWidth="2" />
      <path d="m19.6 19.6 2.6 2.6" stroke="#FFFFFF" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}
