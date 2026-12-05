/** Every error text the customer can see that does not come from the API itself, in one place. */

/** Same limit as the API's UPLOAD_MAX_MB, checked before sending (saves a long upload on mobile data). */
export const MAX_UPLOAD_MB = 15;

export const MSG = {
  serverDown: "We can't reach our server right now. Please check back in a minute and try again.",
  noInternet: "You're offline. Check your internet connection and try again.",
  serverError: 'Something went wrong on our side. Please try again in a moment.',
  tooBig: `This photo is too large. Please choose one under ${MAX_UPLOAD_MB} MB.`,
  wrongType: 'This file type is not supported. Please choose a JPEG, PNG or HEIC (iPhone) photo.',
  emptyFile: 'This file is empty. Please choose another photo.',
  uploadLost: 'The upload stopped because the connection was lost. Please try again.',
  pollLost: 'Connection lost — still trying to reach our server…',
  pollTimeout: 'Checking is taking longer than usual. Please try again in a few minutes.',
  noOrder: 'We could not find this order. Open it from the same browser you used, or log in to your account.',
  needLogin: 'Please log in to see this page.',
  byStatus: {
    400: 'Something in the request was not right. Please try again.',
    401: 'Please log in to continue.',
    403: "You don't have access to this.",
    404: 'We could not find what you were looking for.',
    409: "That can't be done right now. Please reload the page.",
    413: `This photo is too large. Please choose one under ${MAX_UPLOAD_MB} MB.`,
    415: 'This file type is not supported. Please choose a JPEG, PNG or HEIC (iPhone) photo.',
    429: 'Too many tries in a short time. Please wait a few minutes and try again.',
  } as Record<number, string>,
};
