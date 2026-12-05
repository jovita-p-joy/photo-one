/** Links between the flow pages, built from the order itself (so they work after a reload too). */
import type {Order} from '../api/types';
import {selectionQuery} from './selection';

/** Back to the camera for a new photo of the same order; retake=1 shows why the last one failed. */
export function cameraUrl(order: Order, retake = false): string {
  const sel = {country: order.country_code, doc: order.document_slug, subject: order.subject === 'infant' ? 'baby' : order.subject} as const;
  return `/camera.html?${selectionQuery(sel)}&order=${order.id}${retake ? '&retake=1' : ''}`;
}

export const checkUrl = (orderId: string) => `/check.html?order=${orderId}`;
export const payUrl = (orderId: string) => `/pay.html?order=${orderId}`;
export const orderUrl = (orderId: string) => `/orders/${orderId}`;

/** Names for the API's output ids. */
export function outputName(id: string | null): string {
  return ({print: 'Print size', digital: 'Digital upload', sheet: '4×6 print sheet'} as Record<string, string>)[id ?? ''] ?? (id ?? 'Photo');
}
