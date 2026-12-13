/** Atelier's mark: the outline of an easel, in the text color (follows light and dark mode). */
export function AtelierMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 64 64"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M32 4 V12" />
      <rect x="14" y="12" width="36" height="26" rx="3" />
      <path d="M8 40 H56" />
      <path d="M22 40 L15 60 M42 40 L49 60 M32 40 V56" />
    </svg>
  )
}
