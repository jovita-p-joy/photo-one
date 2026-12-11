import {LIVE} from './config';
import type {Guide} from './liveChecks';

export type GuideTone = 'neutral' | 'ready';

/**
 * Oval head outline + the final photo's frame, drawn in camera-frame pixels (viewBox = frame
 * size), so it lines up exactly with the video under it. The parent mirrors it together with the
 * video. Text never goes in here (it would be mirrored too).
 * Everything outside the frame is darkened, so the framed area reads as the final photo (the
 * frame has the output photo's exact width / height).
 */
export function GuideOverlay({guide, tone}: {guide: Guide; tone: GuideTone}) {
  const {frameW: W, frameH: H, crop, oval} = guide;
  const stroke = tone === 'ready' ? '#12b886' : '#d9d6cf' /* neutral grey while adjusting */;
  return (
    <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden>
      <defs>
        <mask id="guide-hole">
          <rect width={W} height={H} fill="white" />
          <rect x={crop.x} y={crop.y} width={crop.w} height={crop.h} fill="black" />
        </mask>
      </defs>
      {/* Dim everything outside the photo's frame */}
      <rect width={W} height={H} fill={`rgb(14 23 38 / ${LIVE.outsideDim})`} mask="url(#guide-hole)" />
      {/* The final photo's shape (where the server will crop) */}
      <rect
        x={crop.x}
        y={crop.y}
        width={crop.w}
        height={crop.h}
        fill="none"
        stroke="rgba(255,255,255,0.75)"
        strokeWidth={1.5}
        strokeDasharray="6 6"
        vectorEffect="non-scaling-stroke"
      />
      {/* A faint dark line under the oval keeps it visible on the white studio preview */}
      <ellipse cx={oval.cx} cy={oval.cy} rx={oval.rx} ry={oval.ry} fill="none" stroke="rgb(14 23 38 / 0.28)" strokeWidth={tone === 'ready' ? 8 : 6} vectorEffect="non-scaling-stroke" />
      <ellipse
        cx={oval.cx}
        cy={oval.cy}
        rx={oval.rx}
        ry={oval.ry}
        fill="none"
        stroke={stroke}
        strokeWidth={tone === 'ready' ? 5 : 3}
        vectorEffect="non-scaling-stroke"
        style={{transition: 'stroke 200ms, stroke-width 200ms'}}
      />
    </svg>
  );
}
