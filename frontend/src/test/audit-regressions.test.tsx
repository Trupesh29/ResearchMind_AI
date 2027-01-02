import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  act,
  render,
  screen,
  fireEvent,
  waitFor,
  within,
} from "@testing-library/react";
import { WorkspaceModal } from "../components/workspace/WorkspaceModal";
import { PdfViewerModal } from "../components/library/PdfViewerModal";
import { LibraryPage } from "../pages/LibraryPage";
import { ModelLabPage } from "../pages/ModelLabPage";
import { DashboardPage } from "../pages/DashboardPage";
import { QualityCenterPage } from "../pages/QualityCenterPage";
import { ResearchAssistantPage } from "../pages/ResearchAssistantPage";
import { ResearchExplorerPage } from "../pages/ResearchExplorerPage";
import * as client from "../api/client";

const workspace = (id: string, name = id) => ({
  id,
  name,
  description: null,
  created_at: "2026-10-15T00:00:00Z",
  paper_count: 1,
  ready_count: 1,
});

const paper = (id: string, overrides: Record<string, unknown> = {}) =>
  ({
    id,
    workspace_id: "ws-1",
    original_filename: `${id}.pdf`,
    title: `Title ${id}`,
    authors: [],
    publication_year: 2020,
    keywords: [],
    metadata_source: null,
    page_count: 5,
    size_bytes: 1000,
    status: "ready",
    quality: null,
    created_at: "2026-10-15T00:00:00Z",
    current_run_id: "run",
    published_run_id: "run",
    ...overrides,
  }) as any;

const page = (items: any[], next: string | null = null, total?: number) => ({
  items,
  next_cursor: next,
  total_count: total ?? items.length,
});

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState({}, "", "/");
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
    workspace("ws-1"),
  ]);
  vi.spyOn(client.api, "listPapers").mockResolvedValue(page([paper("p1")]));
  vi.spyOn(client.assistantApi, "listConversations").mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("WorkspaceModal submission", () => {
  it("keeps the typed values, stays busy while saving, and shows a save failure", async () => {
    let rejectSave: (e: Error) => void = () => {};
    const onSave = vi.fn(
      () => new Promise<void>((_, reject) => (rejectSave = reject)),
    );
    render(
      <WorkspaceModal
        isOpen
        mode="create"
        onSave={onSave}
        onClose={() => {}}
      />,
    );
    const name = screen.getByLabelText(/name/i) as HTMLInputElement;
    fireEvent.change(name, { target: { value: "My study" } });
    fireEvent.submit(name.closest("form")!);

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(name.value).toBe("My study");
    fireEvent.submit(name.closest("form")!);
    expect(onSave).toHaveBeenCalledTimes(1);

    await act(async () => rejectSave(new Error("Name already used")));
    expect(name.value).toBe("My study");
    expect(screen.getByText("Name already used")).toBeInTheDocument();
  });

  it("does not wipe typed text when the parent re-renders with a new onClose", () => {
    const view = (n: number) => (
      <WorkspaceModal
        isOpen
        mode="create"
        onSave={async () => {}}
        onClose={() => void n}
      />
    );
    const { rerender } = render(view(1));
    const name = screen.getByLabelText(/name/i) as HTMLInputElement;
    fireEvent.change(name, { target: { value: "Draft" } });
    rerender(view(2));
    expect(name.value).toBe("Draft");
  });
});

describe("PdfViewerModal header", () => {
  it("exposes the file actions as plain links, not buttons nested in links", () => {
    render(<PdfViewerModal isOpen paper={paper("p1")} onClose={() => {}} />);
    expect(
      screen.getByRole("link", { name: /download original pdf/i }),
    ).toHaveAttribute("download", "p1.pdf");
    expect(
      screen.getByRole("link", { name: /open in new window/i }),
    ).toBeInTheDocument();
    expect(document.querySelector("a button")).toBeNull();
  });
});

describe("LibraryPage recovery and freshness", () => {
  it("retries loading workspaces instead of claiming that none exist", async () => {
    const list = vi
      .spyOn(client.api, "listAllWorkspaces")
      .mockRejectedValueOnce(new Error("Backend down"))
      .mockResolvedValue([workspace("ws-1", "Recovered WS")]);
    render(<LibraryPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Backend down");
    expect(
      screen.queryByText(/No Research Workspaces Yet/i),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Title p1")).toBeInTheDocument();
  });

  it("does not show the previous workspace's papers when the next one fails to load", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "First WS"),
      workspace("ws-2", "Second WS"),
    ]);
    vi.spyOn(client.api, "listPapers").mockImplementation(async (id) => {
      if (id === "ws-2") throw new Error("Papers failed");
      return page([paper("p1")]);
    });
    render(<LibraryPage />);
    await screen.findByText("Title p1");
    fireEvent.click(document.getElementById("workspace-selector-btn")!);
    fireEvent.click(await screen.findByText("Second WS"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Papers failed");
    expect(screen.queryByText("Title p1")).not.toBeInTheDocument();
  });

  it("does not describe a failed upload to an empty library as a failed list", async () => {
    vi.spyOn(client.api, "listPapers").mockResolvedValue(page([]));
    vi.spyOn(client.api, "uploadPapers").mockRejectedValue(
      new Error("Upload broke"),
    );
    render(<LibraryPage />);
    await screen.findByText("No documents in this workspace");
    fireEvent.change(document.getElementById("pdf-upload-input")!, {
      target: {
        files: [new File(["%PDF-1.4"], "a.pdf", { type: "application/pdf" })],
      },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Upload broke");
    expect(
      screen.getByText("No documents in this workspace"),
    ).toBeInTheDocument();
  });

  it("refreshes a paper that is still processing until it is ready", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const list = vi
      .spyOn(client.api, "listPapers")
      .mockResolvedValue(page([paper("p1")]));
    list.mockResolvedValueOnce(page([paper("p1", { status: "processing" })]));
    render(<LibraryPage />);
    await screen.findByText("Title p1");
    const before = list.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    const afterReady = list.mock.calls.length;
    expect(afterReady).toBeGreaterThan(before);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(list.mock.calls.length).toBe(afterReady);
  });
});

describe("QualityCenterPage recovery", () => {
  it("retries the paper list when loading it failed", async () => {
    const list = vi
      .spyOn(client.api, "listPapers")
      .mockRejectedValueOnce(new Error("List failed"))
      .mockResolvedValue(page([paper("p1")]));
    render(<QualityCenterPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("List failed");
    expect(
      screen.queryByText(/No Papers in this Workspace/i),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(
      await screen.findByLabelText("Select Research Paper"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("ResearchExplorerPage discovery", () => {
  it("stays usable when only one of several workspaces fails", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "Good WS"),
      workspace("ws-2", "Bad WS"),
    ]);
    vi.spyOn(client.api, "listPapers").mockImplementation(async (id) => {
      if (id === "ws-2") throw new Error("boom");
      return page([paper("p1")]);
    });
    render(<ResearchExplorerPage onNavigate={vi.fn()} />);
    expect(
      await screen.findByText(/1 workspace source failed/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Unable to discover/i)).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Export Report/i }),
    ).toBeEnabled();
  });

  it("offers only papers that are ready for analysis", async () => {
    vi.spyOn(client.api, "listPapers").mockResolvedValue(
      page([paper("p1"), paper("p2", { status: "failed" })]),
    );
    render(<ResearchExplorerPage onNavigate={vi.fn()} />);
    fireEvent.click(
      screen.getByRole("button", { name: /Multi-Style Summaries/i }),
    );
    const select = await screen.findByLabelText(/Selected Paper/i);
    await within(select).findByRole("option", { name: "Title p1" });
    expect(
      within(select).queryByRole("option", { name: "Title p2" }),
    ).not.toBeInTheDocument();
  });
});

describe("ModelLabPage claims", () => {
  const metrics = (accuracy: number) => ({
    accuracy,
    macro_f1: 0.7977,
    weighted_f1: 0.819,
    classes: ["background", "method", "result"],
    confusion_matrix: [
      [800, 92, 105],
      [84, 495, 26],
      [27, 8, 224],
    ],
    per_class: {
      background: {
        precision: 0.8782,
        recall: 0.8024,
        f1_score: 0.8386,
        support: 997,
      },
      method: {
        precision: 0.8319,
        recall: 0.8182,
        f1_score: 0.825,
        support: 605,
      },
      result: {
        precision: 0.631,
        recall: 0.8649,
        f1_score: 0.7296,
        support: 259,
      },
    },
  });

  it("names the evaluated model and compares it with the majority class of the same split", async () => {
    vi.spyOn(client.intelligenceApi, "getModelLabReports").mockResolvedValue({
      readiness: null,
      baselines: null,
      distilbert_trial: {
        execution: { resumed_from_step: 15 },
        validation_metrics: {
          accuracy: 0.5873,
          macro_f1: 0.2467,
          per_class: {
            background: { support: 538 },
            method: { support: 255 },
            result: { support: 123 },
          },
        },
      },
      test_evaluation: {
        model_name: "TF-IDF + LogisticRegression Baseline",
        sample_count: 1861,
        ...metrics(0.8162),
      },
    } as any);
    render(<ModelLabPage onNavigate={vi.fn()} />);
    expect(
      await screen.findByText(/TF-IDF \+ LogisticRegression Baseline/i),
    ).toBeInTheDocument();
    // 997 of 1,861 test samples are "background": 53.57% majority accuracy.
    expect(screen.getByText(/\+28\.05/)).toBeInTheDocument();
    expect(screen.queryByText(/22\.89/)).not.toBeInTheDocument();
    expect(screen.getByText(/0\.2467/)).toBeInTheDocument();
    expect(
      screen.getByText(/No better than always predicting the largest class/i),
    ).toBeInTheDocument();
  });

  it("documents a training command that exists in the repository", () => {
    vi.spyOn(client.intelligenceApi, "getModelLabReports").mockResolvedValue({
      readiness: null,
      baselines: null,
      distilbert_trial: null,
      test_evaluation: null,
    } as any);
    render(<ModelLabPage onNavigate={vi.fn()} />);
    expect(document.body.textContent).not.toMatch(/ml\.train/);
    expect(document.body.textContent).toMatch(/train_scicite_distilbert/);
  });

  it("tells the user when the reports cannot be loaded", async () => {
    vi.spyOn(client.intelligenceApi, "getModelLabReports").mockRejectedValue(
      new Error("offline"),
    );
    render(<ModelLabPage onNavigate={vi.fn()} />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("DashboardPage", () => {
  const show = () =>
    render(
      <DashboardPage
        onNavigateToLibrary={() => {}}
        readyStatus="online"
        readyData={null}
        configData={null}
      />,
    );

  it("reports a failed count as unavailable, not as zero papers", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockRejectedValue(
      new Error("offline"),
    );
    show();
    // The app shell already raises the alert when the backend is offline.
    expect(await screen.findByRole("status")).toHaveTextContent("offline");
    expect(screen.queryByText("0")).not.toBeInTheDocument();
  });

  it("does not present shipped features as future work", async () => {
    show();
    await waitFor(() =>
      expect(document.body.textContent).toContain("In 1 of 1 workspace"),
    );
    expect(document.body.textContent).not.toMatch(/in Week 2/);
  });
});

describe("ResearchAssistantPage evidence and errors", () => {
  const conversation = (paperId: string) => ({
    id: "conv-1",
    workspace_id: "ws-1",
    title: "Thread",
    created_at: "2026-10-16T10:00:00Z",
    updated_at: "2026-10-16T10:00:00Z",
    messages: [
      {
        id: "m1",
        conversation_id: "conv-1",
        role: "assistant",
        content: "A grounded claim [1].",
        is_abstention: false,
        citations: [
          {
            citation_id: "[1]",
            passage_id: "c1",
            paper_id: paperId,
            paper_title: "Removed Paper",
            page_number: 3,
            exact_quote: "Quote from the removed paper.",
            score: 0.03,
          },
        ],
        selected_paper_ids: [paperId],
        created_at: "2026-10-16T10:00:00Z",
      },
    ],
  });

  const openThread = async (paperId: string) => {
    vi.spyOn(client.assistantApi, "listConversations").mockResolvedValue([
      {
        id: "conv-1",
        workspace_id: "ws-1",
        title: "Thread",
        message_count: 1,
        created_at: "2026-10-16T10:00:00Z",
        updated_at: "2026-10-16T10:00:00Z",
      },
    ]);
    vi.spyOn(client.assistantApi, "getConversation").mockResolvedValue(
      conversation(paperId) as any,
    );
    render(<ResearchAssistantPage onNavigate={vi.fn()} />);
    const picker = await screen.findByLabelText("Conversation");
    fireEvent.change(picker, { target: { value: "conv-1" } });
  };

  it("opens a cited paper that is not in the ready list", async () => {
    vi.spyOn(client.api, "getPaper").mockResolvedValue(
      paper("beyond-list", { title: "Paper 51" }),
    );
    await openThread("beyond-list");
    fireEvent.click(await screen.findByText(/Removed Paper \(p\.3\)/));
    await waitFor(() =>
      expect(document.querySelector("iframe")?.getAttribute("src")).toContain(
        "/papers/beyond-list/file#page=3",
      ),
    );
    expect(
      (screen.getByLabelText("Evidence paper") as HTMLSelectElement).value,
    ).toBe("beyond-list");
  });

  it("never shows a citation quote over a different paper's PDF", async () => {
    vi.spyOn(client.api, "getPaper").mockRejectedValue(
      new client.ApiClientError(
        { code: "NOT_FOUND", message: "Paper not found" } as any,
        404,
      ),
    );
    await openThread("deleted-paper");
    fireEvent.click(await screen.findByText(/Removed Paper \(p\.3\)/));
    expect(
      await screen.findByTestId("evidence-quote-banner"),
    ).toHaveTextContent("Quote from the removed paper.");
    expect(document.querySelector("iframe")).toBeNull();
    expect(
      screen.getByText(/cited paper is no longer available/i),
    ).toBeInTheDocument();
  });

  it("gives the question back when the request fails", async () => {
    vi.spyOn(client.assistantApi, "query").mockRejectedValue(
      new Error("Provider down"),
    );
    render(<ResearchAssistantPage onNavigate={vi.fn()} />);
    const input = (await screen.findByLabelText(
      "Research question",
    )) as HTMLInputElement;
    await waitFor(() => expect(input).toBeEnabled());
    fireEvent.change(input, { target: { value: "What was measured?" } });
    fireEvent.submit(input.closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("Provider down");
    expect(input.value).toBe("What was measured?");
    expect(screen.queryByTestId("chat-message-user")).not.toBeInTheDocument();
  });

  it("reports a failed paper list instead of claiming the workspace is empty", async () => {
    vi.spyOn(client.api, "listPapers").mockRejectedValue(
      new Error("Paper list failed"),
    );
    render(<ResearchAssistantPage onNavigate={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Paper list failed",
    );
    expect(
      screen.queryByText(/No ready papers found/i),
    ).not.toBeInTheDocument();
  });

  it("says so when more papers are ready than the selector can offer", async () => {
    const many = Array.from({ length: 50 }, (_, i) => paper(`p${i}`));
    vi.spyOn(client.api, "listPapers").mockResolvedValue(page(many, "c", 63));
    render(<ResearchAssistantPage onNavigate={vi.fn()} />);
    expect(
      await screen.findByText(/first 50 of 63 ready papers/i),
    ).toBeInTheDocument();
  });

  it("names every control for assistive technology", async () => {
    await openThread("p1");
    for (const label of ["Evidence paper", "Evidence page", "Conversation"]) {
      expect(screen.getByLabelText(label)).toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "concise" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("log")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /Retrieval Engine Inspection/i }),
    );
    expect(screen.getByLabelText("Evidence search query")).toBeInTheDocument();
    expect(screen.getByLabelText("Retrieval mode")).toBeInTheDocument();
  });
});
