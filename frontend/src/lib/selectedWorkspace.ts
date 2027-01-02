// The workspace chosen on one page is the one every page and the top bar show.
export const SELECTED_WORKSPACE_KEY = "researchmind_selected_workspace_id";
export const WORKSPACE_SELECTION_EVENT = "researchmind:workspace-selection";

export function getSelectedWorkspaceId(): string | null {
  try {
    return localStorage.getItem(SELECTED_WORKSPACE_KEY);
  } catch {
    return null; // Storage can be blocked, for example in private windows
  }
}

/** Store the selection and tell listeners, also when the same workspace was renamed. */
export function setSelectedWorkspaceId(id: string | null): void {
  try {
    if (id) localStorage.setItem(SELECTED_WORKSPACE_KEY, id);
    else localStorage.removeItem(SELECTED_WORKSPACE_KEY);
  } catch {
    // Storage can be blocked; the pages still work, only the choice is not kept
  }
  window.dispatchEvent(new Event(WORKSPACE_SELECTION_EVENT));
}
