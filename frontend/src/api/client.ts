import {
  ApiErrorDetail,
  ChunksListResponse,
  HealthResponse,
  PageBlocksResponse,
  PagesListResponse,
  PaperItem,
  PaperListResponse,
  PaperStatusResponse,
  PaperUploadBatchResponse,
  PublicConfigResponse,
  ReadyResponse,
  RetrievalQueryResponse,
  SectionsListResponse,
  WorkspaceCreatePayload,
  WorkspaceDetail,
  WorkspaceItem,
  WorkspaceListResponse,
  WorkspaceUpdatePayload,
  ResearchQueryRequest,
  ResearchAssistantResponse,
  ConversationSummary,
  ConversationDetail,
  PaperSectionsResponse,
  PaperSummaryResponse,
  SummaryStyle,
  ComparisonMatrixResponse,
  ExperimentExtractResponse,
  ReportStatusResponse,
  ModelLabReportsResponse,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

export class ApiClientError extends Error {
  public code: string;
  public details: Record<string, any>;
  public requestId?: string;
  public statusCode?: number;

  constructor(error: ApiErrorDetail, statusCode?: number) {
    super(error.message);
    this.name = "ApiClientError";
    this.code = error.code;
    this.details = error.details || {};
    this.requestId = error.request_id;
    this.statusCode = statusCode;
  }
}

async function request<T>(
  endpoint: string,
  options: RequestInit = {},
): Promise<T> {
  const url = `${API_BASE}${endpoint.startsWith("/") ? endpoint : `/${endpoint}`}`;

  const headers = new Headers(options.headers || {});
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }

  // Handle JSON vs FormData Content-Type
  const isFormData =
    typeof FormData !== "undefined" && options.body instanceof FormData;
  if (!isFormData && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  try {
    const res = await fetch(url, {
      ...options,
      headers,
    });

    if (!res.ok) {
      let errorData: any = null;
      try {
        errorData = await res.json();
      } catch {
        // Response was not JSON
      }

      if (errorData && errorData.error) {
        throw new ApiClientError(errorData.error, res.status);
      }

      const detailMessage =
        errorData && typeof errorData.detail === "string"
          ? errorData.detail
          : null;

      throw new ApiClientError(
        {
          code: `HTTP_${res.status}`,
          message:
            detailMessage ||
            res.statusText ||
            "An error occurred during the request.",
        },
        res.status,
      );
    }

    // Support empty 204 No Content responses safely
    if (res.status === 204) {
      return null as T;
    }

    return (await res.json()) as T;
  } catch (err: any) {
    if (err instanceof ApiClientError) {
      throw err;
    }
    if (err?.name === "AbortError") {
      throw err;
    }
    // Network or client-side connection error
    throw new ApiClientError({
      code: "NETWORK_ERROR",
      message:
        "Unable to connect to the ResearchMind API server. Please ensure the backend is running.",
      details: { original_error: err?.message || String(err) },
    });
  }
}

export const api = {
  getHealth: () => request<HealthResponse>("/health"),
  getReady: () => request<ReadyResponse>("/ready"),
  getPublicConfig: () => request<PublicConfigResponse>("/config/public"),

  // Workspaces
  listWorkspaces: (cursor?: string | null, limit: number = 50) => {
    const params = new URLSearchParams();
    if (cursor) params.set("cursor", cursor);
    if (limit) params.set("limit", String(limit));
    const qs = params.toString();
    return request<WorkspaceListResponse>(`/workspaces${qs ? `?${qs}` : ""}`);
  },
  listAllWorkspaces: async (): Promise<WorkspaceItem[]> => {
    let all: WorkspaceItem[] = [];
    let cursor: string | null = null;
    do {
      const res = await api.listWorkspaces(cursor, 100);
      all = all.concat(res.items);
      cursor = res.next_cursor;
    } while (cursor);
    return all;
  },
  getWorkspace: (id: string) => request<WorkspaceDetail>(`/workspaces/${id}`),
  createWorkspace: (data: WorkspaceCreatePayload) =>
    request<WorkspaceItem>("/workspaces", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateWorkspace: (id: string, data: WorkspaceUpdatePayload) =>
    request<WorkspaceItem>(`/workspaces/${id}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  deleteWorkspace: (id: string) =>
    request<void>(`/workspaces/${id}`, {
      method: "DELETE",
    }),

  // Papers
  uploadPapers: (workspaceId: string, files: File[]) => {
    const formData = new FormData();
    formData.append("workspace_id", workspaceId);
    for (const file of files) {
      formData.append("files", file);
    }
    return request<PaperUploadBatchResponse>("/papers", {
      method: "POST",
      body: formData,
    });
  },
  listPapers: (
    workspaceId: string,
    options: {
      status?: string;
      q?: string;
      cursor?: string | null;
      limit?: number;
      signal?: AbortSignal;
    } = {},
  ) => {
    const params = new URLSearchParams();
    params.set("workspace_id", workspaceId);
    if (options.status) params.set("status", options.status);
    if (options.q && options.q.trim()) params.set("q", options.q.trim());
    if (options.cursor) params.set("cursor", options.cursor);
    if (options.limit) params.set("limit", String(options.limit));
    return request<PaperListResponse>(`/papers?${params.toString()}`, {
      signal: options.signal,
    });
  },
  /** Every paper in a workspace, following each page, so pickers never drop papers silently. */
  listAllPapers: async (
    workspaceId: string,
    options: { status?: string; signal?: AbortSignal } = {},
  ): Promise<PaperItem[]> => {
    let all: PaperItem[] = [];
    let cursor: string | null = null;
    do {
      const res: PaperListResponse = await api.listPapers(workspaceId, {
        ...options,
        cursor,
        limit: 100,
      });
      all = all.concat(res?.items ?? []);
      cursor = res?.next_cursor ?? null;
    } while (cursor);
    return all;
  },
  getPaper: (id: string) => request<PaperItem>(`/papers/${id}`),
  getPaperStatus: (id: string, signal?: AbortSignal) =>
    request<PaperStatusResponse>(`/papers/${id}/status`, { signal }),
  reprocessPaper: (id: string) =>
    request<PaperStatusResponse>(`/papers/${id}/reprocess`, {
      method: "POST",
    }),
  getPaperPages: (id: string, signal?: AbortSignal) =>
    request<PagesListResponse>(`/papers/${id}/pages`, { signal }),
  getPaperBlocks: (id: string, pageNumber: number, signal?: AbortSignal) =>
    request<PageBlocksResponse>(`/papers/${id}/pages/${pageNumber}/blocks`, {
      signal,
    }),
  getPaperChunks: (
    id: string,
    options: {
      page?: number;
      section?: string;
      limit?: number;
      cursor?: string | null;
      signal?: AbortSignal;
    } = {},
  ) => {
    const params = new URLSearchParams();
    if (options.page !== undefined) params.set("page", String(options.page));
    if (options.section && options.section.trim())
      params.set("section", options.section.trim());
    if (options.limit !== undefined) params.set("limit", String(options.limit));
    if (options.cursor) params.set("cursor", options.cursor);
    const qs = params.toString();
    return request<ChunksListResponse>(
      `/papers/${id}/chunks${qs ? `?${qs}` : ""}`,
      { signal: options.signal },
    );
  },
  getPaperSections: (id: string, signal?: AbortSignal) =>
    request<SectionsListResponse>(`/papers/${id}/sections`, { signal }),
  getPaperFileUrl: (id: string) => `${API_BASE}/papers/${id}/file`,
  deletePaper: (id: string) =>
    request<void>(`/papers/${id}`, {
      method: "DELETE",
    }),
};
export const retrievalApi = {
  query: (
    payload: {
      workspace_id: string;
      query: string;
      selected_paper_ids: string[];
      top_k?: number;
      mode?: "hybrid" | "dense" | "sparse";
    },
    signal?: AbortSignal,
  ) =>
    request<RetrievalQueryResponse>("/retrieval/query", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }),
};

export const assistantApi = {
  query: (payload: ResearchQueryRequest, signal?: AbortSignal) =>
    request<ResearchAssistantResponse>("/research/query", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }),
  listConversations: (workspaceId: string, signal?: AbortSignal) =>
    request<ConversationSummary[]>(
      `/research/conversations?workspace_id=${encodeURIComponent(workspaceId)}`,
      { signal },
    ),
  getConversation: (conversationId: string, signal?: AbortSignal) =>
    request<ConversationDetail>(
      `/research/conversations/${encodeURIComponent(conversationId)}`,
      { signal },
    ),
  deleteConversation: (conversationId: string) =>
    request<void>(
      `/research/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    ),
};

export const intelligenceApi = {
  getSections: (paperId: string, signal?: AbortSignal) =>
    request<PaperSectionsResponse>(`/explorer/papers/${paperId}/sections`, {
      signal,
    }),
  getSummary: (
    paperId: string,
    style: SummaryStyle = "simple",
    signal?: AbortSignal,
  ) =>
    request<PaperSummaryResponse>("/explorer/summaries", {
      method: "POST",
      body: JSON.stringify({ paper_id: paperId, style }),
      signal,
    }),
  getComparison: (
    workspaceId: string,
    paperAId: string,
    paperBId: string,
    signal?: AbortSignal,
  ) =>
    request<ComparisonMatrixResponse>("/comparison/matrix", {
      method: "POST",
      body: JSON.stringify({
        workspace_id: workspaceId,
        paper_a_id: paperAId,
        paper_b_id: paperBId,
      }),
      signal,
    }),
  extractExperiments: (paperId: string, signal?: AbortSignal) =>
    request<ExperimentExtractResponse>("/experiments/extract", {
      method: "POST",
      body: JSON.stringify({ paper_id: paperId }),
      signal,
    }),
  generateReport: (
    payload: {
      workspace_id: string;
      title?: string;
      paper_ids: string[];
      summary_style?: string;
      include_comparison?: boolean;
      include_experiments?: boolean;
    },
    signal?: AbortSignal,
  ) =>
    request<ReportStatusResponse>("/reports/generate", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }),
  getReportStatus: (reportId: string, signal?: AbortSignal) =>
    request<ReportStatusResponse>(`/reports/${reportId}`, { signal }),
  getReportDownloadUrl: (reportId: string) =>
    `${API_BASE}/reports/${reportId}/download`,
  getModelLabReports: (signal?: AbortSignal) =>
    request<ModelLabReportsResponse>("/model-lab/reports", { signal }),
};
