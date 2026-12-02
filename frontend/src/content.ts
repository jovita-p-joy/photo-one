/**
 * All copy lives here. Prices are placeholders until Photo One confirms them.
 */

export const brand = {
  name: 'PHOTO ONE',
  collection: 'Passport & visa photos',
  tagline: 'Official photos from your phone',
};

export const nav: [label: string, href: string][] = [
  ['How it works', '#film'],
  ['Countries', '#countries'],
  ['Pricing', '#pricing'],
  ['Help', '#help'],
];

/** Starts the real flow: a separate page of the same site (country → camera → checks → download). */
export const cta = {label: 'Start your photo', href: './start.html'};

type HeadlinePart = {t: string; i?: boolean};

export const hero: {headline: HeadlinePart[][]; line: string} = {
  // Headline lines: roman parts render as capitals, italic parts stay lower-case.
  headline: [
    [{t: 'Studio-perfect'}],
    [{t: 'passport photos,'}],
    [{t: 'from your phone.', i: true}],
  ],
  line: 'Guided capture, automatic checks and official sizes for 6 countries — in about two minutes.',
};

export type Step = {
  id: string;
  index: string;
  eyebrow: string;
  name: [string, string];
  subtitle: string;
  description: string;
  image: string;
  caption: string;
  specs: [label: string, value: string][];
  meta: string;
  /** Shown in the How-it-works panel beside the film. */
  guide: {title: string; line: string};
};

const media = (f: string) => `${import.meta.env.BASE_URL}media/${f}`;

/** One card per hold in the film: capture → clean-up → official size. */
export const products: Step[] = [
  {
    id: 'capture',
    index: '01',
    eyebrow: 'Step one · Capture',
    name: ['Guided', 'capture'],
    subtitle: 'Live face tracking, right in your browser',
    description:
      'The oval turns green when your distance, angle and light are right — then it takes the photo for you. The camera feed never leaves your phone.',
    image: media('step-capture.webp'),
    caption: 'Auto-capture when everything is green',
    specs: [
      ['Live checks', 'Distance · angle · light'],
      ['Works on', 'iPhone · Android · laptop'],
      ['Takes', 'About 30 seconds'],
    ],
    meta: '~30 sec',
    guide: {
      title: 'Line up your face',
      line: 'Follow the on-screen hints. When the oval turns green, the photo is taken for you.',
    },
  },
  {
    id: 'clean',
    index: '02',
    eyebrow: 'Step two · Clean-up',
    name: ['Studio', 'background'],
    subtitle: 'Background, light and colour corrected',
    description:
      'Your background becomes the exact colour each country asks for, and uneven light is evened out — only where that country’s rules allow edits.',
    image: media('step-clean.webp'),
    caption: 'Before · after',
    specs: [
      ['Background', 'White · grey · cream'],
      ['Lighting', 'Auto-balanced'],
      ['Edits', 'Follows each country’s rules'],
    ],
    meta: '~5 sec',
    guide: {
      title: 'Background and light fixed',
      line: 'Your background becomes the colour your country asks for, and uneven light is evened out.',
    },
  },
  {
    id: 'size',
    index: '03',
    eyebrow: 'Step three · Official size',
    name: ['Cut to', 'the millimetre'],
    subtitle: 'Measured against the official rules',
    description:
      'Head height, eye line and margins are measured and cropped to spec, then exported as a portal-ready file and a 4×6 print sheet.',
    image: media('step-size.webp'),
    caption: 'Head 34 mm · 35 × 45 mm',
    specs: [
      ['Countries', '6 supported'],
      ['Files', 'JPG · PNG'],
      ['Print', '4×6 in sheet'],
    ],
    meta: 'Instant',
    guide: {
      title: 'Cropped to the official size',
      line: 'Head size and eye line are measured to the millimetre. Download the file or print a sheet.',
    },
  },
];

export const countries = [
  {code: 'AE', name: 'UAE', docs: 'Visa · Emirates ID'},
  {code: 'IN', name: 'India', docs: 'Passport'},
  {code: 'US', name: 'USA', docs: 'Visa · Passport'},
  {code: 'GB', name: 'UK', docs: 'Passport'},
  {code: 'EU', name: 'Schengen', docs: 'Visa'},
  {code: 'CA', name: 'Canada', docs: 'Visa · Passport'},
];

export const pricing = {
  note: 'Digital file + 4×6 print sheet',
  title: ['Everything you need', 'for one application'],
  price: 35, // placeholder
};

export const outro = {
  line1: 'Three steps.',
  line2: ['One ', 'perfect photo.'],
};

export const closing = {
  eyebrow: 'Ready in about two minutes',
  title: ['Get it right', 'first time'],
  body: 'Pick your country and document, follow the camera, and download a compliant photo plus a print-ready sheet. Photos the system isn’t sure about are double-checked by our team.',
};

export const footer = {
  columns: [
    ['Photos', ['Passport photos', 'Visa photos', 'Emirates ID', 'Print sheets']],
    ['Countries', ['UAE', 'India', 'USA', 'UK', 'Schengen', 'Canada']],
    ['Help', ['How it works', 'Photo rules', 'Privacy', 'Contact']],
  ] as [string, string[]][],
  concept: 'Homepage concept for Photo One. Prices shown are placeholders.',
};

export const formatPrice = (n: number) =>
  new Intl.NumberFormat('en-AE', {style: 'currency', currency: 'AED', maximumFractionDigits: 0}).format(n);
