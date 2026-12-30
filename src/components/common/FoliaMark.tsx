import React, { useId } from 'react';

interface FoliaMarkProps {
  className?: string;
}

/** Folia brand emblem: folded manuscript folio + sculpted cobalt leaf + discovery spark. */
export const FoliaMark: React.FC<FoliaMarkProps> = ({ className = 'size-6' }) => {
  const uid = useId().replace(/:/g, '');
  const bg = `folia-bg-${uid}`;
  const glow = `folia-glow-${uid}`;
  const rim = `folia-rim-${uid}`;
  const page = `folia-page-${uid}`;
  const leaf = `folia-leaf-${uid}`;
  const vein = `folia-vein-${uid}`;
  const spark = `folia-spark-${uid}`;

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 512 512"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <defs>
        <linearGradient id={bg} x1="48" y1="32" x2="464" y2="480" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#17233A" />
          <stop offset="52%" stopColor="#0E1729" />
          <stop offset="100%" stopColor="#090E1A" />
        </linearGradient>
        <radialGradient
          id={glow}
          cx="0"
          cy="0"
          r="1"
          gradientUnits="userSpaceOnUse"
          gradientTransform="translate(152 128) rotate(42) scale(360 320)"
        >
          <stop offset="0%" stopColor="#3B82F6" stopOpacity="0.34" />
          <stop offset="65%" stopColor="#1D4ED8" stopOpacity="0.08" />
          <stop offset="100%" stopColor="#090E1A" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={rim} x1="64" y1="32" x2="448" y2="480" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#93C5FD" stopOpacity="0.45" />
          <stop offset="45%" stopColor="#3B82F6" stopOpacity="0.18" />
          <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.08" />
        </linearGradient>
        <linearGradient id={page} x1="128" y1="108" x2="296" y2="352" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#FFFFFF" />
          <stop offset="60%" stopColor="#E8EEF7" />
          <stop offset="100%" stopColor="#CBD5E1" />
        </linearGradient>
        <linearGradient id={leaf} x1="392" y1="112" x2="148" y2="376" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#60A5FA" />
          <stop offset="42%" stopColor="#2563EB" />
          <stop offset="100%" stopColor="#1D4ED8" />
        </linearGradient>
        <linearGradient id={vein} x1="142" y1="378" x2="322" y2="188" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#E0F2FE" />
          <stop offset="100%" stopColor="#FFFFFF" />
        </linearGradient>
        <linearGradient id={spark} x1="336" y1="312" x2="396" y2="372" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#FDE68A" />
          <stop offset="55%" stopColor="#FBBF24" />
          <stop offset="100%" stopColor="#F59E0B" />
        </linearGradient>
      </defs>

      <rect x="16" y="16" width="480" height="480" rx="112" fill={`url(#${bg})`} />
      <rect x="16" y="16" width="480" height="480" rx="112" fill={`url(#${glow})`} />
      <rect x="20" y="20" width="472" height="472" rx="108" stroke={`url(#${rim})`} strokeWidth="5" />

      <path
        d="M136 146C136 126.118 152.118 110 172 110H270C278 110 285 113 290 119L324 153C329 158 332 165 332 173V272C332 326 286 368 228 368H172C152.118 368 136 351.882 136 332V146Z"
        fill={`url(#${page})`}
      />
      <path d="M276 112V150C276 158.837 283.163 166 292 166H330L276 112Z" fill="#CBD5E1" />
      <path
        d="M152 362C140 302 162 224 224 172C274 130 334 114 394 110C392 178 372 248 320 302C270 354 206 372 152 362Z"
        fill={`url(#${leaf})`}
      />
      <path
        d="M126 392C168 344 218 290 316 196"
        stroke={`url(#${vein})`}
        strokeWidth="22"
        strokeLinecap="round"
      />
      <path
        d="M366 304C368 328 374 334 398 336C374 338 368 344 366 368C364 344 358 338 334 336C358 334 364 328 366 304Z"
        fill={`url(#${spark})`}
      />
    </svg>
  );
};
