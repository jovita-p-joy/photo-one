/**
 * Phone or laptop, decided once per page load.
 * A touch-only screen (coarse pointer, no hover) = phone or tablet: it has a native camera app
 * that takes a much better still photo than a browser video frame, so the camera page opens
 * that by default. Laptops (mouse or trackpad, even with a touch screen) keep the live guide.
 * Not the user-agent string: it lies (iPad says "Macintosh") and changes between versions.
 */
export const IS_PHONE: boolean =
  typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(pointer: coarse) and (hover: none)').matches;
