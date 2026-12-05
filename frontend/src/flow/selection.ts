/**
 * What the customer chose on the start page (step 1), handed to the next steps.
 * Kept in the URL (so a link or a reload keeps it) and in sessionStorage (so a page that
 * is opened without the query string, e.g. after "Back", still knows it).
 */
export type Subject = 'adult' | 'child' | 'baby';
export type Selection = {country: string; doc: string; subject: Subject};

const KEY = 'photoone.selection';
const SUBJECTS: Subject[] = ['adult', 'child', 'baby'];

export function saveSelection(sel: Selection): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(sel));
  } catch {
    // Private mode / storage disabled: the URL still carries the selection.
  }
}

export function selectionQuery(sel: Selection): string {
  return new URLSearchParams(sel).toString();
}

/** URL first, then sessionStorage. null = nothing chosen yet (send the user to step 1). */
export function readSelection(): Selection | null {
  const q = new URLSearchParams(location.search);
  let doc = q.get('doc');
  let country = q.get('country') ?? '';
  let subject = q.get('subject');
  if (!doc) {
    try {
      const saved = JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as Partial<Selection> | null;
      doc = saved?.doc ?? null;
      country = saved?.country ?? '';
      subject = saved?.subject ?? null;
    } catch {
      return null;
    }
  }
  // Slugs are lower-case words joined by hyphens (same pattern the backend enforces).
  if (!doc || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(doc)) return null;
  return {doc, country, subject: SUBJECTS.includes(subject as Subject) ? (subject as Subject) : 'adult'};
}
