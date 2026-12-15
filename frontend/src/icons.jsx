/**
 * Inline vector icons (one consistent family, 1.6px rounded strokes) and the
 * Sukoon Fiber app mark. No emoji or icon-font dependencies.
 */

const STROKE = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": "true",
  focusable: "false",
};

function Svg({ size = 20, children, ...rest }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" {...STROKE} {...rest}>
      {children}
    </svg>
  );
}

export function BrandMark({ size = 36, className = "" }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 40 40"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="1" y="1" width="38" height="38" rx="11.5" fill="#F5F5F7" />
      <path
        d="M8 15.2c2.9-4.2 5.5-4.2 8.4 0s5.5 4.2 8.4 0 5.5-4.2 8.2 0"
        fill="none"
        stroke="#050506"
        strokeWidth="2.1"
        strokeLinecap="round"
      />
      <path
        d="M8 22.4c2.9-4.2 5.5-4.2 8.4 0s5.5 4.2 8.4 0 5.5-4.2 8.2 0"
        fill="none"
        stroke="#050506"
        strokeWidth="2.1"
        strokeLinecap="round"
        opacity="0.4"
      />
      <circle cx="31" cy="29.5" r="1.6" fill="#050506" />
    </svg>
  );
}

export function SendIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M12 19V5" />
      <path d="m5.5 11.5 6.5-6.5 6.5 6.5" />
    </Svg>
  );
}

export function PlusIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M12 5v14M5 12h14" />
    </Svg>
  );
}

export function ArrowRightIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M5 12h14" />
      <path d="m13 6 6 6-6 6" />
    </Svg>
  );
}

export function WifiOffIcon({ size = 20, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M3 3l18 18" />
      <path d="M8.6 16.4a4.9 4.9 0 0 1 6.8 0" />
      <path d="M5.2 13a9.8 9.8 0 0 1 3.7-2.3" />
      <path d="M15.1 10.7A9.8 9.8 0 0 1 18.8 13" />
      <path d="M2.2 9.6a14.4 14.4 0 0 1 4.2-2.8" />
      <path d="M9.8 6.9a14.4 14.4 0 0 1 12 2.7" />
      <circle cx="12" cy="19.6" r="1" fill="currentColor" stroke="none" />
    </Svg>
  );
}

export function SpeedIcon({ size = 20, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M4 16.5a8 8 0 1 1 16 0" />
      <path d="m12 16.5 3.7-4.7" />
      <circle cx="12" cy="16.5" r="1.3" fill="currentColor" stroke="none" />
      <path d="M4.2 19.5h15.6" opacity="0.45" />
    </Svg>
  );
}

export function ReceiptIcon({ size = 20, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M7 3.5h10A1.5 1.5 0 0 1 18.5 5v14.7l-2.6-1.8-2.6 1.8-2.6-1.8-2.6 1.8L5.5 17.9V5A1.5 1.5 0 0 1 7 3.5z" />
      <path d="M9 8.3h6M9 12.2h6" />
    </Svg>
  );
}

export function TicketIcon({ size = 20, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M4.5 8A2.5 2.5 0 0 1 7 5.5h10A2.5 2.5 0 0 1 19.5 8v1.4a2.6 2.6 0 0 0 0 5.2V16A2.5 2.5 0 0 1 17 18.5H7A2.5 2.5 0 0 1 4.5 16v-1.4a2.6 2.6 0 0 0 0-5.2V8z" />
      <path d="M14.8 7v10" strokeDasharray="2 2.6" />
    </Svg>
  );
}

export function ShieldCheckIcon({ size = 20, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M12 3.2 5.6 5.7v5.5c0 4.3 2.6 7.4 6.4 9.6 3.8-2.2 6.4-5.3 6.4-9.6V5.7L12 3.2z" />
      <path d="m9.2 12 1.9 1.9 3.8-3.9" />
    </Svg>
  );
}

export function LockIcon({ size = 16, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <rect x="5" y="10.4" width="14" height="10.1" rx="2.3" />
      <path d="M8.4 10.4V8a3.6 3.6 0 0 1 7.2 0v2.4" />
    </Svg>
  );
}

export function ClockIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 1.8" />
    </Svg>
  );
}

export function CheckIcon({ size = 16, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="m5 12.6 4.2 4.2L19 7.2" />
    </Svg>
  );
}

export function LogoutIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M10 4.6H6.6A1.6 1.6 0 0 0 5 6.2v11.6a1.6 1.6 0 0 0 1.6 1.6H10" />
      <path d="M14.6 8 18.6 12l-4 4" />
      <path d="M18.6 12H9.4" />
    </Svg>
  );
}

export function AlertIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.6v5.2" />
      <circle cx="12" cy="16.2" r="0.95" fill="currentColor" stroke="none" />
    </Svg>
  );
}

export function PhoneIcon({ size = 18, ...rest }) {
  return (
    <Svg size={size} {...rest}>
      <path d="M6.9 3.9 9.1 3.5a1.2 1.2 0 0 1 1.3.8l1 2.9a1.2 1.2 0 0 1-.4 1.3l-1.6 1.2a12.3 12.3 0 0 0 4.9 4.9l1.2-1.6a1.2 1.2 0 0 1 1.3-.4l2.9 1a1.2 1.2 0 0 1 .8 1.3l-.4 2.2a1.3 1.3 0 0 1-1.3 1.1c-7.8 0-12.9-5.1-12.9-12.9a1.3 1.3 0 0 1 1-1.4z" />
    </Svg>
  );
}
