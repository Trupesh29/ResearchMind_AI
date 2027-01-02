// Screens must agree with each other and with the server: one workspace label everywhere,
// counts that say where papers are, and no card or label that claims more than is true.
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Topbar } from "../components/layout/Topbar";
import { DashboardPage } from "../pages/DashboardPage";
import { LibraryPage } from "../pages/LibraryPage";
import { QualityCenterPage } from "../pages/QualityCenterPage";
import { ResearchExplorerPage } from "../pages/ResearchExplorerPage";
import { setSelectedWorkspaceId } from "../lib/selectedWorkspace";
import * as client from "../api/client";

const workspace = (id: string, name: string, counts: Record<string, number> = {}) => ({
  id,
  name,
  description: null,
  created_at: "2026-10-15T00:00:00Z",
  paper_count: 0,
  ready_count: 0,
  failed_count: 0,
  ...counts,
});

const paper = (id: string, workspaceId = "ws-1") =>
  ({
    id,
    workspace_id: workspaceId,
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
  }) as any;

const page = (items: any[], next: string | null = null) => ({
  items,
  next_cursor: next,
  total_count: items.length,
});

const config = {
  project_name: "ResearchMind AI",
  api_version: "0.1.0",
  environment: "development",
  max_upload_mb: 25,
  auth_enabled: false,
  embedding_model: "sentence-transformers/all-MiniLM-L6-v2",
  generator_provider: "mock",
  default_user: { email: "local@researchmind.ai", display_name: "Local Researcher" },
} as any;

const mockReady = {
  status: "ready",
  checks: {
    database: { status: "healthy", message: "Connected and schema verified" },
    storage: { status: "healthy", message: "Storage directory writable" },
    generator: {
      provider: "mock",
      model: null,
      configured: true,
      connectivity: "offline",
      status: "mock_offline",
      message: "Offline: answers quote your papers; no AI model is called",
    },
  },
} as any;

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  window.history.replaceState({}, "", "/");
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("Top bar workspace label", () => {
  const showTopbar = () =>
    render(
      <Topbar
        onOpenMobileNav={() => {}}
        readyStatus="online"
        readyData={null}
        configData={config}
        onRefreshStatus={() => {}}
        isRefreshing={false}
      />,
    );

  it("names the workspace the pages are using and follows a switch", async () => {
    const names: Record<string, string> = { "ws-1": "Stream WS", "ws-2": "Test papers" };
    vi.spyOn(client.api, "getWorkspace").mockImplementation(
      async (id: string) => workspace(id, names[id]) as any,
    );
    localStorage.setItem("researchmind_selected_workspace_id", "ws-1");
    showTopbar();
    expect(await screen.findByText("Stream WS")).toBeInTheDocument();
    expect(screen.queryByText(/^Research workspace$/)).not.toBeInTheDocument();

    act(() => setSelectedWorkspaceId("ws-2"));
    expect(await screen.findByText("Test papers")).toBeInTheDocument();
  });

  it("says when no workspace is selected", async () => {
    showTopbar();
    expect(await screen.findByText("No workspace selected")).toBeInTheDocument();
  });
});

describe("Dashboard counts", () => {
  const showDashboard = (readyStatus: "online" | "offline" = "online") =>
    render(
      <DashboardPage
        onNavigateToLibrary={() => {}}
        readyStatus={readyStatus}
        readyData={readyStatus === "online" ? mockReady : null}
        configData={config}
      />,
    );

  it("says how many workspaces actually hold the papers", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "Stream WS"),
      workspace("ws-2", "Test papers", { paper_count: 2, ready_count: 2 }),
    ] as any);
    showDashboard();
    await waitFor(() => expect(document.body.textContent).toContain("In 1 of 2 workspaces"));
    expect(document.body.textContent).not.toContain("Across 2 workspaces");
  });

  it("shows real processing and failed counts instead of placeholder dashes", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "A", { paper_count: 4, ready_count: 1, failed_count: 1 }),
      workspace("ws-2", "B", { paper_count: 1, ready_count: 0, failed_count: 0 }),
    ] as any);
    showDashboard();
    const processing = await screen.findByRole("group", { name: "Still processing" });
    const failed = screen.getByRole("group", { name: "Failed to process" });
    await waitFor(() => expect(processing).toHaveTextContent("3"));
    expect(failed).toHaveTextContent("1");
    expect(screen.queryByText("Extraction Jobs")).not.toBeInTheDocument();
  });

  it("does not name a model the offline answer mode never calls", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([]);
    showDashboard();
    await waitFor(() =>
      expect(document.body.textContent).toContain("None (answers quote your papers)"),
    );
    expect(document.body.textContent).not.toContain("gpt-4o-mini");
  });

  it("does not show features as active while the server is unreachable", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockRejectedValue(new Error("offline"));
    showDashboard("offline");
    await screen.findByRole("status");
    expect(screen.queryByText("Foundation Ready")).not.toBeInTheDocument();
    expect(screen.queryByText(/^Active$/)).not.toBeInTheDocument();
  });
});

describe("Library empty workspace", () => {
  it("points to the other workspaces that hold papers and switches to one", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "Stream WS"),
      workspace("ws-2", "Test papers", { paper_count: 2, ready_count: 2 }),
    ] as any);
    const list = vi
      .spyOn(client.api, "listPapers")
      .mockImplementation(async (id: string) =>
        id === "ws-2" ? page([paper("p1", "ws-2"), paper("p2", "ws-2")]) : page([]),
      );
    localStorage.setItem("researchmind_selected_workspace_id", "ws-1");
    render(<LibraryPage />);

    const switchButton = await screen.findByRole("button", { name: /Test papers \(2 papers\)/ });
    fireEvent.click(switchButton);
    await waitFor(() => expect(list).toHaveBeenCalledWith("ws-2", expect.anything()));
    expect(await screen.findByText("Title p1")).toBeInTheDocument();
    expect(localStorage.getItem("researchmind_selected_workspace_id")).toBe("ws-2");
  });

  it("warns that deleting a paper cannot be undone", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "Stream WS", { paper_count: 1, ready_count: 1 }),
    ] as any);
    vi.spyOn(client.api, "listPapers").mockResolvedValue(page([paper("p1")]));
    render(<LibraryPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete p1.pdf" }));
    expect(await screen.findByText(/cannot be undone/i)).toBeInTheDocument();
  });
});

describe("Quality Center execution state", () => {
  it("calls the stage of a finished paper its last stage, not its active one", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "A", { paper_count: 1, ready_count: 1 }),
    ] as any);
    vi.spyOn(client.api, "listPapers").mockResolvedValue(page([paper("p1")]));
    vi.spyOn(client.api, "getPaper").mockResolvedValue(paper("p1"));
    vi.spyOn(client.api, "getPaperStatus").mockResolvedValue({
      status: "ready",
      stage: "indexing",
      substate: "ready",
      progress: 1,
      attempt: 1,
      error: null,
      stages: [],
      run_id: "run",
      current_run_id: "run",
      published_run_id: "run",
      is_stale: false,
    } as any);
    vi.spyOn(client.api, "getPaperChunks").mockResolvedValue(page([]) as any);
    vi.spyOn(client.api, "getPaperSections").mockResolvedValue({ items: [] } as any);
    vi.spyOn(client.api, "getPaperPages").mockResolvedValue({ items: [] } as any);
    window.history.replaceState({}, "", "/quality?paper=p1");
    render(<QualityCenterPage />);
    expect(await screen.findByText("Last Stage:")).toBeInTheDocument();
    expect(screen.queryByText("Active Stage:")).not.toBeInTheDocument();
  });
});

describe("Paper lists are complete", () => {
  const twoPages = async (_id: string, options: any = {}) =>
    options.cursor === "c2" ? page([paper("p-late")]) : page([paper("p-early")], "c2");

  it("Research Explorer offers papers beyond the first page", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "A", { paper_count: 2, ready_count: 2 }),
    ] as any);
    vi.spyOn(client.api, "listPapers").mockImplementation(twoPages as any);
    render(<ResearchExplorerPage onNavigate={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Multi-Style Summaries/ }));
    await waitFor(() =>
      expect(screen.getAllByRole("option", { name: /Title p-late/ }).length).toBeGreaterThan(0),
    );
  });

  it("Quality Center offers papers beyond the first page", async () => {
    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      workspace("ws-1", "A", { paper_count: 2, ready_count: 2 }),
    ] as any);
    vi.spyOn(client.api, "listPapers").mockImplementation(twoPages as any);
    render(<QualityCenterPage />);
    await waitFor(() =>
      expect(screen.getAllByRole("option", { name: /Title p-late/ }).length).toBeGreaterThan(0),
    );
  });
});
