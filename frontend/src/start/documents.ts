/**
 * Documents per country, summarised from backend/engine/rules/*.json.
 * In the full app this list comes from the API (GET /countries) so the
 * admin can edit it; it's inlined here for the homepage prototype.
 */
export type Doc = {
  slug: string;
  name: string;
  size: string;
  background: string;
  note: string;
  /** Key rules shown in the summary (from the official sources in the rule files). */
  rules: string[];
};

export type Country = {code: string; name: string; docs: Doc[]};

export const COUNTRIES: Country[] = [
  {
    code: 'AE',
    name: 'UAE',
    docs: [
      {slug: 'ae-visa', name: 'UAE visa', size: '43 × 55 mm', background: 'White', note: 'No glasses · mouth closed, no teeth', rules: ['Face fills 70–80% of the photo', 'Plain pure-white background', 'No glasses', 'Neutral face, mouth closed, no teeth', 'Religious head covering OK if face edges show', 'Digital: 1016 × 1300 px JPEG (600 DPI)']},
      {slug: 'ae-emirates-id', name: 'Emirates ID / residence', size: '35 × 45 mm', background: 'White', note: 'Must differ from your current ID photo', rules: ['Head about 34 mm, chin to crown', 'Plain pure-white background', 'No glasses', 'Neutral face, mouth closed, no teeth', 'Must differ from your current ID / passport photo', 'Digital: 827 × 1063 px JPEG (600 DPI)']},
    ],
  },
  {
    code: 'IN',
    name: 'India',
    docs: [{slug: 'in-passport', name: 'Indian passport', size: '51 × 51 mm + digital 630 × 810 px', background: 'White', note: 'No glasses · head and top of shoulders', rules: ['Head fills 70–80% of the photo height', 'Plain white background', 'No glasses', 'Eyes open, neutral face, mouth closed', 'Religious head covering OK if full face shows', 'Digital: 630 × 810 px JPEG']}],
  },
  {
    code: 'US',
    name: 'USA',
    docs: [
      {slug: 'us-visa', name: 'US visa (DS-160)', size: '51 × 51 mm · digital ≤ 240 KB', background: 'White or off-white', note: 'No edits allowed — stand in front of a white wall', rules: ['Head 25–35 mm, chin to top of head', 'White or off-white, no shadows', 'No glasses', 'Natural smile OK, mouth closed', 'No editing allowed — background must be real', 'Digital: square 600–1200 px, ≤ 240 KB JPEG']},
      {slug: 'us-passport', name: 'US passport', size: '51 × 51 mm', background: 'White or off-white', note: 'No glasses · natural smile is fine', rules: ['Head 25–35 mm, chin to top of head', 'White or off-white, no shadows', 'No glasses', 'Natural smile OK, mouth closed', 'No editing allowed — background must be real', 'Print on matte or glossy photo paper']},
    ],
  },
  {
    code: 'GB',
    name: 'UK',
    docs: [{slug: 'gb-passport', name: 'UK passport', size: 'Digital (uncropped) + 35 × 45 mm print', background: 'Cream or light grey', note: 'Photo must be taken in the last month', rules: ['Head 29–34 mm, chin to crown (print)', 'Plain cream or light grey, clear contrast', 'Glasses only if needed — no tint or glare', 'Plain expression, mouth closed', 'Taken in the last month', 'Digital: uncropped, ≥ 600 × 750 px, 50 KB–10 MB']}],
  },
  {
    code: 'EU',
    name: 'Schengen',
    docs: [{slug: 'eu-schengen-visa', name: 'Schengen visa', size: '35 × 45 mm', background: 'Light grey or white', note: 'Glasses only if needed, no glare', rules: ['Head 32–36 mm, chin to crown', 'Light grey or white background', 'Glasses only if needed — no tint or glare', 'Neutral face, mouth closed', 'Religious head covering OK if face shows', 'Check your embassy for extra rules']}],
  },
  {
    code: 'CA',
    name: 'Canada',
    docs: [
      {slug: 'ca-visitor-visa', name: 'Canada visitor visa', size: '35 × 45 mm', background: 'White or light', note: 'Neutral expression, no smile', rules: ['Head 31–36 mm, chin to crown', 'Plain white or light background', 'Neutral face — no smile, mouth closed', 'Glasses OK if not tinted, no glare', 'Face square to the camera', 'Taken in the last 6 months']},
      {slug: 'ca-passport', name: 'Canadian passport', size: '50 × 70 mm', background: 'White or light', note: 'Neutral expression, no smile', rules: ['Head 31–36 mm, chin to crown', 'Plain white or light background', 'Neutral face — no smile, mouth closed', 'Glasses OK if not tinted, no glare', 'Babies: no hands in the photo', 'Taken in the last 6 months']},
    ],
  },
];

export const SUBJECTS = [
  {id: 'adult', label: 'Adult'},
  {id: 'child', label: 'Child (under 10)'},
  {id: 'baby', label: 'Baby (under 1)'},
] as const;
