import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  act,
} from "@testing-library/react";
import { App } from "../app/App";
import * as client from "../api/client";

const mockWorkspace = {
  id: "ws-test-1",
  name: "Machine Learning Research",
  description: "NLP and Transformers",
  paper_count: 2,
  ready_count: 2,
  created_at: "2026-10-15T00:00:00Z",
};

const mockPaper = {
  id: "paper-test-1",
  workspace_id: "ws-test-1",
  original_filename: "attention_is_all_you_need.pdf",
  title: "Attention Is All You Need",
  authors: ["Vaswani et al."],
  publication_year: 2017,
  keywords: ["transformer", "attention"],
  metadata_source: null,
  page_count: 15,
  size_bytes: 2048000,
  status: "ready" as const,
  quality: null,
  created_at: "2026-10-15T00:00:00Z",
  current_run_id: "run-test-1",
  published_run_id: "run-test-1",
};

describe("Role-Specific Route and Page Separation Suite", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
    window.history.pushState({}, "", "/");

    vi.spyOn(client.api, "getReady").mockResolvedValue({
      status: "ready",
      checks: {
        database: { status: "healthy", message: "Connected" },
        storage: { status: "healthy", message: "Writable" },
        ml_environment: {
          torch_installed: true,
          sentence_transformers_installed: true,
          faiss_installed: true,
          runtime_status: "verified",
          model_loaded: true,
        },
        generator: {
          provider: "mock",
          model: "gpt-4o-mini",
          configured: true,
          connectivity: "verified",
          status: "ready",
          message: "Ready",
        },
      },
    });

    vi.spyOn(client.api, "getPublicConfig").mockResolvedValue({
      project_name: "ResearchMind AI",
      api_version: "0.1.0",
      environment: "development",
      max_upload_mb: 25,
      auth_enabled: false,
      embedding_model: "sentence-transformers/all-MiniLM-L6-v2",
      generator_provider: "mock",
      default_user: {
        email: "local@researchmind.ai",
        display_name: "Local Researcher",
      },
    });

    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      mockWorkspace,
    ]);
    vi.spyOn(client.api, "listPapers").mockResolvedValue({
      items: [mockPaper],
      next_cursor: null,
      total_count: 1,
    });
    vi.spyOn(client.api, "getPaperStatus").mockResolvedValue({
      status: "ready",
      stage: "indexing",
      progress: 1.0,
      attempt: 1,
      run_id: "run-test-1",
      current_run_id: "run-test-1",
      published_run_id: "run-test-1",
      stages: [
        { stage: "validating", status: "completed", attempt: 1 },
        { stage: "extracting", status: "completed", attempt: 1 },
        { stage: "sectioning", status: "completed", attempt: 1 },
        { stage: "chunking", status: "completed", attempt: 1 },
        { stage: "embedding", status: "completed", attempt: 1 },
        { stage: "indexing", status: "completed", attempt: 1 },
      ],
    });
    vi.spyOn(client.api, "getPaperChunks").mockResolvedValue({
      items: [
        {
          id: "chunk-1",
          paper_id: "paper-test-1",
          run_id: "run-test-1",
          chunk_index: 0,
          page_start: 1,
          page_end: 1,
          section: "Abstract",
          text: "The dominant sequence transduction models are based on complex recurrent or convolutional neural networks.",
          token_count: 24,
          block_ids: ["b1"],
          is_excluded: false,
          created_at: "2026-10-15T00:00:00Z",
        },
      ],
      total: 1,
      run_id: "run-test-1",
    });
    vi.spyOn(client.api, "getPaperSections").mockResolvedValue({
      items: [
        {
          id: "sec-1",
          paper_id: "paper-test-1",
          run_id: "run-test-1",
          section_index: 0,
          section: "Abstract",
          page_start: 1,
          page_end: 1,
          block_ids: ["b1"],
          created_at: "2026-10-15T00:00:00Z",
        },
      ],
      total: 1,
      run_id: "run-test-1",
    });
    vi.spyOn(client.api, "getPaperPages").mockResolvedValue({
      items: [
        {
          page_number: 1,
          char_count: 1500,
          extraction_status: "success",
          flags: [],
        },
      ],
      total_pages: 1,
      run_id: "run-test-1",
    });
  });

  it("renders LandingPage on / with product introduction and no upload controls or QC banner", async () => {
    window.history.pushState({}, "", "/");
    render(<App />);

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      /Evidence-First/i,
    );
    expect(
      screen.getByText(/Traceable\. Grounded\. Verified\./i),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Select PDF Files/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText(/Quality Center Inspection Guidance/i),
    ).not.toBeInTheDocument();
  });

  it("renders DashboardPage on /dashboard with workspace overview counts and no dropzone", async () => {
    window.history.pushState({}, "", "/dashboard");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Workspace Dashboard/i,
      );
    });
    expect(
      screen.getByText(/Overview of uploaded research documents/i),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Open Library/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Select PDF Files/i }),
    ).not.toBeInTheDocument();
  });

  it("renders LibraryPage on /library with upload dropzone and paper list, with no initialQualityMode banner", async () => {
    window.history.pushState({}, "", "/library");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Research Paper Library/i,
      );
    });
    expect(
      screen.getByRole("button", { name: /Select PDF Files/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText(/Quality Center Inspection Guidance/i),
    ).not.toBeInTheDocument();
  });

  it("navigates from LibraryPage to QualityCenterPage with ?paper= when Quality action is clicked", async () => {
    window.history.pushState({}, "", "/library");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Attention Is All You Need")).toBeInTheDocument();
    });

    const qualityBtn = screen.getByRole("button", {
      name: /Quality Center for attention_is_all_you_need\.pdf/i,
    });
    fireEvent.click(qualityBtn);

    await waitFor(() => {
      expect(window.location.pathname).toBe("/quality");
      expect(window.location.search).toBe("?paper=paper-test-1");
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Quality Center/i,
      );
    });
  });

  it("restores the inspected paper after leaving Quality Center", async () => {
    window.history.pushState({}, "", "/quality");
    render(<App />);
    const paperSelect = await screen.findByLabelText("Select Research Paper");
    await waitFor(() =>
      expect(
        paperSelect.querySelector('option[value="paper-test-1"]'),
      ).not.toBeNull(),
    );
    fireEvent.change(paperSelect, { target: { value: "paper-test-1" } });
    fireEvent.click(screen.getByRole("button", { name: /Research Explorer/i }));
    await waitFor(() => expect(window.location.pathname).toBe("/explorer"));
    fireEvent.click(screen.getByRole("button", { name: /Quality Center/i }));
    await waitFor(() =>
      expect(screen.getByLabelText("Select Research Paper")).toHaveValue(
        "paper-test-1",
      ),
    );
  });

  it("renders QualityCenterPage on /quality with 6-stage pipeline, paper selector, and no upload dropzone", async () => {
    window.history.pushState({}, "", "/quality");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Quality Center/i,
      );
    });

    expect(screen.getByText(/6-stage ingestion pipeline/i)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Select PDF Files/i }),
    ).not.toBeInTheDocument();

    // Select paper from dropdown
    await waitFor(() => {
      expect(
        screen.getByLabelText(/Select Research Paper/i),
      ).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Select Research Paper/i), {
      target: { value: "paper-test-1" },
    });

    await waitFor(() => {
      expect(
        screen.getByText(/6-Stage Processing Pipeline/i),
      ).toBeInTheDocument();
      expect(screen.getByText("Validating")).toBeInTheDocument();
      expect(screen.getByText("Extracting")).toBeInTheDocument();
      expect(screen.getByText("Sectioning")).toBeInTheDocument();
      expect(screen.getByText("Chunking")).toBeInTheDocument();
      expect(screen.getByText("Embedding")).toBeInTheDocument();
      expect(screen.getByText("Indexing")).toBeInTheDocument();
    });
  });

  it("deep-links directly into QualityCenterPage with ?paper= query parameter", async () => {
    window.history.pushState({}, "", "/quality?paper=paper-test-1");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Quality Center/i,
      );
      expect(
        screen.getByText(/6-Stage Processing Pipeline/i),
      ).toBeInTheDocument();
      expect(screen.getByText("Attention Is All You Need")).toBeInTheDocument();
    });
  });

  it("never shows the previous paper's chunks while the next paper loads", async () => {
    vi.spyOn(client.api, "listPapers").mockResolvedValue({
      items: [
        mockPaper,
        { ...mockPaper, id: "paper-test-2", title: "Second Paper" },
      ],
      next_cursor: null,
      total_count: 2,
    });
    const firstPaperChunks = await client.api.getPaperChunks("paper-test-1");
    vi.spyOn(client.api, "getPaperChunks").mockImplementation((paperId) =>
      paperId === "paper-test-1"
        ? Promise.resolve(firstPaperChunks)
        : new Promise(() => {}),
    );
    window.history.pushState({}, "", "/quality?paper=paper-test-1");
    render(<App />);

    fireEvent.click(await screen.findByRole("tab", { name: /Chunks \(1\)/i }));
    expect(
      await screen.findByText(/dominant sequence transduction/i),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Select Research Paper"), {
      target: { value: "paper-test-2" },
    });

    expect(
      await screen.findByText("Loading extracted chunks..."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/dominant sequence transduction/i),
    ).not.toBeInTheDocument();
  });

  it("displays honest error state when deep-linked paper does not exist", async () => {
    window.history.pushState({}, "", "/quality?paper=non-existent-id");
    render(<App />);

    await waitFor(() => {
      expect(
        screen.getByText(/Deep-Linked Paper Not Found/i),
      ).toBeInTheDocument();
      expect(screen.getByText(/non-existent-id/i)).toBeInTheDocument();
    });
  });

  it("renders ResearchExplorerPage on /explorer with available capabilities", async () => {
    window.history.pushState({}, "", "/explorer");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Research Explorer/i,
      );
      expect(
        screen.queryByText(/Planned.*Phase|Active.*Phase/i),
      ).not.toBeInTheDocument();
      expect(
        screen.getByRole("heading", { name: /Two-Paper Comparison/i }),
      ).toBeInTheDocument();
      expect(screen.getByText(/Hybrid Index Retrieval/i)).toBeInTheDocument();
    });
  });

  it("renders ResearchAssistantPage on /assistant with available capabilities", async () => {
    window.history.pushState({}, "", "/assistant");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Research Assistant/i,
      );
      expect(
        screen.queryByText(/Planned.*Phase|Active.*Phase/i),
      ).not.toBeInTheDocument();
      expect(screen.getByText(/Conversational Grounding/i)).toBeInTheDocument();
      expect(screen.getByText(/Explicit Abstention/i)).toBeInTheDocument();
    });
  });

  it("renders ModelLabPage on /model-lab with CLI reproducibility", async () => {
    window.history.pushState({}, "", "/model-lab");
    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Model Lab/i,
      );
      expect(
        screen.queryByText(/Planned.*Phase|Active.*Phase/i),
      ).not.toBeInTheDocument();
      expect(screen.getByText(/SciCite Intent Taxonomy/i)).toBeInTheDocument();
      expect(
        screen.getByText(/CLI-Driven Training & Reproducibility/i),
      ).toBeInTheDocument();
    });
  });

  it("omits development badges and highlights a single active item", async () => {
    window.history.pushState({}, "", "/quality?paper=paper-test-1");
    render(<App />);

    // Verify badges in sidebar
    expect(
      screen.queryByText(/Planned.*Phase|Active.*Phase/i),
    ).not.toBeInTheDocument();

    // Verify Quality Center is the single active nav button
    const qualityNavBtns = screen.getAllByRole("button", {
      name: /Quality Center/i,
    });
    expect(qualityNavBtns[0]).toHaveStyle({ color: "var(--blue-action)" });

    const libraryNavBtns = screen.getAllByRole("button", {
      name: /Paper Library/i,
    });
    expect(libraryNavBtns[0]).toHaveStyle({ color: "var(--text-secondary)" });
  });

  describe("Quality Center Workspace Request Fencing (P5-F3)", () => {
    it("fences workspace requests and discards late responses from previous workspace", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      const wsB = {
        id: "ws-b",
        name: "Workspace B",
        description: "New Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };

      const paperA = {
        ...mockPaper,
        id: "paper-a",
        workspace_id: "ws-a",
        title: "Paper from Stale Workspace A",
      };
      const paperB = {
        ...mockPaper,
        id: "paper-b",
        workspace_id: "ws-b",
        title: "Paper from Fresh Workspace B",
      };

      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA, wsB]);

      let resolveWsA: (value: any) => void = () => {};
      const pendingPromiseA = new Promise((resolve) => {
        resolveWsA = resolve;
      });

      vi.spyOn(client.api, "listPapers").mockImplementation(
        (wsId: string, _options?: any) => {
          if (wsId === "ws-a") {
            return pendingPromiseA as any;
          }
          if (wsId === "ws-b") {
            return Promise.resolve({
              items: [paperB],
              next_cursor: null,
              total_count: 1,
            });
          }
          return Promise.resolve({
            items: [],
            next_cursor: null,
            total_count: 0,
          });
        },
      );

      window.history.pushState({}, "", "/quality");
      render(<App />);

      // Workspace selector should be present
      await waitFor(() => {
        expect(screen.getByLabelText("Select Workspace")).toBeInTheDocument();
      });

      // Switch to Workspace B while A is still pending
      const wsSelect = screen.getByLabelText("Select Workspace");
      fireEvent.change(wsSelect, { target: { value: "ws-b" } });

      // Workspace B resolves and displays Paper B
      await waitFor(() => {
        expect(
          screen.getByText(/Paper from Fresh Workspace B/i),
        ).toBeInTheDocument();
      });

      // Now resolve the delayed Workspace A request
      resolveWsA({
        items: [paperA],
        next_cursor: null,
        total_count: 1,
      });

      // Wait a moment and confirm Paper A NEVER overwrites Paper B
      await new Promise((r) => setTimeout(r, 50));
      expect(
        screen.queryByText(/Paper from Stale Workspace A/i),
      ).not.toBeInTheDocument();
      expect(
        screen.getByText(/Paper from Fresh Workspace B/i),
      ).toBeInTheDocument();
    });

    it("ignores errors from superseded workspace requests without displaying error banner", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      const wsB = {
        id: "ws-b",
        name: "Workspace B",
        description: "New Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };

      const paperB = {
        ...mockPaper,
        id: "paper-b",
        workspace_id: "ws-b",
        title: "Paper from Fresh Workspace B",
      };

      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA, wsB]);

      let rejectWsA: (reason?: any) => void = () => {};
      const pendingPromiseA = new Promise((_, reject) => {
        rejectWsA = reject;
      });

      vi.spyOn(client.api, "listPapers").mockImplementation((wsId: string) => {
        if (wsId === "ws-a") {
          return pendingPromiseA as any;
        }
        if (wsId === "ws-b") {
          return Promise.resolve({
            items: [paperB],
            next_cursor: null,
            total_count: 1,
          });
        }
        return Promise.resolve({
          items: [],
          next_cursor: null,
          total_count: 0,
        });
      });

      window.history.pushState({}, "", "/quality");
      render(<App />);

      await waitFor(() => {
        expect(screen.getByLabelText("Select Workspace")).toBeInTheDocument();
      });

      // Switch to Workspace B
      const wsSelect = screen.getByLabelText("Select Workspace");
      fireEvent.change(wsSelect, { target: { value: "ws-b" } });

      await waitFor(() => {
        expect(
          screen.getByText(/Paper from Fresh Workspace B/i),
        ).toBeInTheDocument();
      });

      // Reject A with network error
      rejectWsA(new Error("Workspace A connection dropped"));

      await new Promise((r) => setTimeout(r, 50));
      // No error banner should be displayed
      expect(
        screen.queryByText(/Workspace A connection dropped/i),
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText(/Failed to load papers for workspace/i),
      ).not.toBeInTheDocument();
      expect(
        screen.getByText(/Paper from Fresh Workspace B/i),
      ).toBeInTheDocument();
    });

    it("clears inspection data, selection and URL paper param on workspace switch", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      const wsB = {
        id: "ws-b",
        name: "Workspace B",
        description: "New Workspace",
        paper_count: 0,
        ready_count: 0,
        created_at: "2026-10-15T00:00:00Z",
      };

      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA, wsB]);
      vi.spyOn(client.api, "listPapers").mockImplementation((wsId: string) => {
        if (wsId === "ws-a") {
          return Promise.resolve({
            items: [mockPaper],
            next_cursor: null,
            total_count: 1,
          });
        }
        return Promise.resolve({
          items: [],
          next_cursor: null,
          total_count: 0,
        });
      });

      window.history.pushState({}, "", "/quality?paper=paper-test-1");
      render(<App />);

      // Initially paper is loaded and selected
      await waitFor(() => {
        expect(
          screen.getByText("Attention Is All You Need"),
        ).toBeInTheDocument();
      });

      // Switch workspace to B
      const wsSelect = screen.getByLabelText("Select Workspace");
      fireEvent.change(wsSelect, { target: { value: "ws-b" } });

      // Invariant: ?paper= is removed from URL and old paper is not shown
      await waitFor(() => {
        expect(window.location.search).not.toContain("paper=");
        expect(
          screen.queryByText("Attention Is All You Need"),
        ).not.toBeInTheDocument();
      });
    });

    it("aborts in-flight listPapers AbortSignal when QualityCenterPage unmounts", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA]);

      let capturedSignal: AbortSignal | undefined;
      vi.spyOn(client.api, "listPapers").mockImplementation(
        (_wsId: string, options?: any) => {
          capturedSignal = options?.signal;
          return new Promise(() => {}); // never resolves
        },
      );

      window.history.pushState({}, "", "/quality");
      const { unmount } = render(<App />);

      await waitFor(() => {
        expect(capturedSignal).toBeDefined();
      });

      expect(capturedSignal?.aborted).toBe(false);

      // Unmount the component
      unmount();

      // P5-F9: Signal must be aborted on unmount!
      expect(capturedSignal?.aborted).toBe(true);
    });

    it("discards late listPapers resolution after QualityCenterPage unmounts without affecting newly mounted view", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA]);

      let resolvePromise: any;
      let capturedSignal: AbortSignal | undefined;
      vi.spyOn(client.api, "listPapers").mockImplementation(
        (_wsId: string, options?: any) => {
          capturedSignal = options?.signal;
          return new Promise((resolve) => {
            resolvePromise = resolve;
          });
        },
      );

      window.history.pushState({}, "", "/quality");
      const { unmount } = render(<App />);

      await waitFor(() => {
        expect(resolvePromise).toBeDefined();
        expect(capturedSignal).toBeDefined();
      });

      expect(capturedSignal?.aborted).toBe(false);

      // Unmount the component while request is in flight
      unmount();
      expect(capturedSignal?.aborted).toBe(true);

      // Late resolution occurs after unmount
      await act(async () => {
        resolvePromise({
          items: [mockPaper],
          next_cursor: null,
          total_count: 1,
        });
        await new Promise((r) => setTimeout(r, 20));
      });

      // Mount another route (e.g. LandingPage) and verify no stale Quality Center state or error leaks
      window.history.pushState({}, "", "/");
      render(<App />);

      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Evidence-First/i,
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(
        screen.queryByText("Attention Is All You Need"),
      ).not.toBeInTheDocument();
    });

    it("ignores late listPapers network or abort rejection after unmount without error banner or unhandled exception", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "Old Workspace",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA]);

      let rejectPromise: any;
      let capturedSignal: AbortSignal | undefined;
      vi.spyOn(client.api, "listPapers").mockImplementation(
        (_wsId: string, options?: any) => {
          capturedSignal = options?.signal;
          return new Promise((_, reject) => {
            rejectPromise = reject;
          });
        },
      );

      window.history.pushState({}, "", "/quality");
      const { unmount } = render(<App />);

      await waitFor(() => {
        expect(rejectPromise).toBeDefined();
        expect(capturedSignal).toBeDefined();
      });

      unmount();
      expect(capturedSignal?.aborted).toBe(true);

      // Late rejection occurs after unmount (simulating network error / abort)
      let unhandledThrown = false;
      const errorHandler = (event: ErrorEvent | PromiseRejectionEvent) => {
        unhandledThrown = true;
        event.preventDefault();
      };
      window.addEventListener("unhandledrejection", errorHandler);
      window.addEventListener("error", errorHandler);

      try {
        await act(async () => {
          rejectPromise(new Error("Network failed or aborted after unmount"));
          await new Promise((r) => setTimeout(r, 20));
        });
      } finally {
        window.removeEventListener("unhandledrejection", errorHandler);
        window.removeEventListener("error", errorHandler);
      }

      expect(unhandledThrown).toBe(false);

      // Mount LandingPage and confirm clean state without error alert
      window.history.pushState({}, "", "/");
      render(<App />);

      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Evidence-First/i,
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(
        screen.queryByText(/Network failed or aborted after unmount/i),
      ).not.toBeInTheDocument();
    });

    it("handles rapid A -> B -> A switching correctly without stale state leakage", async () => {
      const wsA = {
        id: "ws-a",
        name: "Workspace A",
        description: "",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      const wsB = {
        id: "ws-b",
        name: "Workspace B",
        description: "",
        paper_count: 1,
        ready_count: 1,
        created_at: "2026-10-15T00:00:00Z",
      };
      const paperA = {
        ...mockPaper,
        id: "paper-a",
        workspace_id: "ws-a",
        title: "Paper Alpha",
      };
      const paperB = {
        ...mockPaper,
        id: "paper-b",
        workspace_id: "ws-b",
        title: "Paper Beta",
      };

      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([wsA, wsB]);

      let resolveA1: any;
      let resolveB: any;
      let resolveA2: any;

      let callCountA = 0;
      vi.spyOn(client.api, "listPapers").mockImplementation(
        (wsId: string, _options?: any) => {
          if (wsId === "ws-a") {
            callCountA++;
            if (callCountA === 1) {
              return new Promise((r) => {
                resolveA1 = r;
              });
            } else {
              return new Promise((r) => {
                resolveA2 = r;
              });
            }
          }
          if (wsId === "ws-b") {
            return new Promise((r) => {
              resolveB = r;
            });
          }
          return Promise.resolve({
            items: [],
            next_cursor: null,
            total_count: 0,
          });
        },
      );

      window.history.pushState({}, "", "/quality");
      render(<App />);

      await waitFor(() => {
        expect(screen.getByLabelText("Select Workspace")).toBeInTheDocument();
      });
      const wsSelect = screen.getByLabelText("Select Workspace");

      // Switch to B while A1 is pending
      fireEvent.change(wsSelect, { target: { value: "ws-b" } });
      await waitFor(() => {
        expect(resolveB).toBeDefined();
      });

      // Switch back to A while B is pending
      fireEvent.change(wsSelect, { target: { value: "ws-a" } });
      await waitFor(() => {
        expect(resolveA2).toBeDefined();
      });

      // Out of order arrivals:
      // Resolve B late (should be ignored)
      resolveB({ items: [paperB], next_cursor: null, total_count: 1 });
      // Resolve A1 late (should be ignored)
      resolveA1({
        items: [{ ...paperA, title: "Stale Alpha 1" }],
        next_cursor: null,
        total_count: 1,
      });
      // Resolve A2 (active)
      resolveA2({ items: [paperA], next_cursor: null, total_count: 1 });

      await waitFor(() => {
        expect(screen.getByText(/Paper Alpha/i)).toBeInTheDocument();
      });
      expect(screen.queryByText(/Paper Beta/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Stale Alpha 1/i)).not.toBeInTheDocument();
    });
  });
});
