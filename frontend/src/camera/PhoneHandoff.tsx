/**
 * Laptops: "Continue on your phone — better camera". A QR code the phone's camera scans:
 * - demo: this camera page, same document (no order, nothing to carry over);
 * - full site: the start page with the same document chosen, so the phone starts its own
 *   order. The laptop's order can't follow: a guest's order belongs to the session cookie in
 *   this browser, and guests have no password to sign in with on the phone. Carrying it over
 *   would need a short-lived hand-off token (a security decision, not made here).
 *
 * The code is made here (qrcode-generator, MIT, no network): the page's CSP allows no other
 * site, and the link never goes through a QR service. Drawn as one SVG path (no innerHTML).
 */
import qrcode from 'qrcode-generator';
import {useMemo} from 'react';
import {selectionQuery, type Selection} from '../flow/selection';

/** The address for the phone: this page (demo) or the start page (full site), same document. */
export function handoffUrl(selection: Selection | null, target: 'camera' | 'start'): string {
  const u = new URL(target === 'camera' ? location.pathname : '/start.html', location.origin);
  u.search = selection ? selectionQuery(selection) : '';
  return u.href;
}

/** QR modules as an SVG path ("M x y h1 v1 h-1 z" per dark square) and its size. */
function qrPath(text: string): {d: string; size: number} {
  const qr = qrcode(0, 'M'); // 0 = smallest version that fits; M = 15 % error correction
  qr.addData(text);
  qr.make();
  const n = qr.getModuleCount();
  let d = '';
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) d += `M${c} ${r}h1v1h-1z`;
  return {d, size: n};
}

const QUIET = 4; // white border around the code, in modules (the QR standard's quiet zone)

export function PhoneHandoff({selection, target}: {selection: Selection | null; target: 'camera' | 'start'}) {
  const url = useMemo(() => handoffUrl(selection, target), [selection, target]);
  const {d, size} = useMemo(() => qrPath(url), [url]);
  // A localhost address means nothing on the phone (it would be the phone itself).
  const local = /^(localhost|127\.|\[::1\])/.test(location.hostname);
  return (
    <div className="mt-3 flex items-center gap-3 rounded-[16px] border border-ink/10 bg-white/70 p-3 text-left short:hidden">
      <svg
        viewBox={`${-QUIET} ${-QUIET} ${size + 2 * QUIET} ${size + 2 * QUIET}`}
        className="size-[104px] shrink-0 rounded-[8px] bg-white"
        shapeRendering="crispEdges"
        role="img"
        aria-label="QR code that opens this page on your phone"
      >
        <path d={d} fill="#0e1726" />
      </svg>
      <div className="min-w-0 text-[13px] leading-[1.4]">
        <p className="font-semibold">Continue on your phone — better camera</p>
        <p className="mt-0.5 text-ink/60">
          {target === 'camera'
            ? "Scan with your phone's camera: this step opens there, same document."
            : "Scan with your phone's camera: it opens with the same document chosen, and you finish the order on the phone."}
        </p>
        {local && <p className="mt-0.5 text-amber-800">This address only works on this computer: open the site by its network address to use the code.</p>}
      </div>
    </div>
  );
}
