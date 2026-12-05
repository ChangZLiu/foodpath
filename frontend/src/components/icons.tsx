/* Generated from the sprite in design index.html. Stroke icons, 24 viewBox, currentColor. */
import type { ReactNode, SVGProps } from 'react';

interface IconProps extends SVGProps<SVGSVGElement> { size?: number; bold?: boolean }

const make = (viewBox: string, body: ReactNode) => function Icon({ size = 24, bold, ...rest }: IconProps) {
  return (
    <svg aria-hidden="true" focusable="false" width={size} height={size} viewBox={viewBox} fill="none" stroke="currentColor"
      strokeWidth={bold ? 2.5 : 2} strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }} {...rest}>{body}</svg>
  );
};

export const LogoIcon = make('0 0 64 64', <><rect width="64" height="64" rx="14" fill="#1E6A4C" stroke="none" /><path d="M14 32h36a18 18 0 0 1-36 0z" fill="#fff" stroke="none" /><path d="M34 12c6 2 8 8 4 14-6-1-8-8-4-14z" fill="#E4F0EA" stroke="none" /></>);
export const ChatIcon = make('0 0 24 24', <><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" /></>);
export const PlanIcon = make('0 0 24 24', <><rect x="5" y="4" width="14" height="17" rx="2" /><path d="M9 4V3h6v1M9 10h6M9 14h6M9 18h3" /></>);
export const MapIcon = make('0 0 24 24', <><path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z" /><circle cx="12" cy="9.5" r="2.5" /></>);
export const SendIcon = make('0 0 24 24', <><path d="M4 12l16-8-6 16-2.5-6.5L4 12z" /></>);
export const MicIcon = make('0 0 24 24', <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></>);
export const BackIcon = make('0 0 24 24', <><path d="M15 5l-7 7 7 7" /></>);
export const ChevronIcon = make('0 0 24 24', <><path d="M9 5l7 7-7 7" /></>);
export const CheckIcon = make('0 0 24 24', <><path d="M5 12.5l4.5 4.5L19 7.5" /></>);
export const InfoIcon = make('0 0 24 24', <><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 7.5v.5" /></>);
export const HelpIcon = make('0 0 24 24', <><circle cx="12" cy="12" r="9" /><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17v.5" /></>);
export const AlertIcon = make('0 0 24 24', <><path d="M12 3l9.5 17h-19L12 3z" /><path d="M12 10v4M12 17v.5" /></>);
export const ExternalIcon = make('0 0 24 24', <><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></>);
export const EatIcon = make('0 0 24 24', <><path d="M7 3v8M5 3v5a2 2 0 0 0 4 0V3M7 11v10M17 21V3c-2.5 1.5-3 5-3 8h3" /></>);
export const PrepareIcon = make('0 0 24 24', <><path d="M5 8h14l-1 13H6L5 8z" /><path d="M9 8V6a3 3 0 0 1 6 0v2" /></>);
export const BusIcon = make('0 0 24 24', <><rect x="5" y="3" width="14" height="15" rx="3" /><path d="M5 11h14M8 18v3M16 18v3M8.5 14.5h.01M15.5 14.5h.01" /></>);
export const WalkIcon = make('0 0 24 24', <><circle cx="13" cy="4.5" r="1.5" /><path d="M10 21l2-6 3 3v3M9 12l2-4 3 1 2 3M11 8l-1 5" /></>);
export const BikeIcon = make('0 0 24 24', <><circle cx="6" cy="16" r="3.5" /><circle cx="18" cy="16" r="3.5" /><path d="M6 16l4-7h5l3 7M10 9l2 7h-6M14 6h2" /></>);
export const CarIcon = make('0 0 24 24', <><path d="M4 16v-4l2-5h12l2 5v4M4 16h16v2H4zM4 12h16" /><path d="M7.5 14.5h.01M16.5 14.5h.01" /></>);
export const CloudIcon = make('0 0 24 24', <><path d="M7 18a4 4 0 1 1 .9-7.9A5 5 0 0 1 17.6 11 3.5 3.5 0 0 1 17 18H7z" /></>);
export const RefreshIcon = make('0 0 24 24', <><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" /></>);
export const OfflineIcon = make('0 0 24 24', <><path d="M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5 13a10 10 0 0 1 5-2.7M14 10.3A10 10 0 0 1 19 13M2 9.5a15 15 0 0 1 4.5-2.8M11 5.1A15 15 0 0 1 22 9.5" /></>);
export const PencilIcon = make('0 0 24 24', <><path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4" /></>);
export const PhoneIcon = make('0 0 24 24', <><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z" /></>);
export const ShareIcon = make('0 0 24 24', <><path d="M12 15V3M8 7l4-4 4 4M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7" /></>);
export const PrintIcon = make('0 0 24 24', <><path d="M7 8V3h10v5M7 17H5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2" /><rect x="7" y="14" width="10" height="7" rx="1" /></>);
export const BookIcon = make('0 0 24 24', <><path d="M4 5a2 2 0 0 1 2-2h14v16H6a2 2 0 0 0-2 2V5zM4 19a2 2 0 0 1 2-2h14" /></>);
export const HomeIcon = make('0 0 24 24', <><path d="M4 11l8-7 8 7M6 9.5V20h4v-5h4v5h4V9.5" /></>);
export const UserIcon = make('0 0 24 24', <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>);
export const CloseIcon = make('0 0 24 24', <><path d="M6 6l12 12M18 6L6 18" /></>);
