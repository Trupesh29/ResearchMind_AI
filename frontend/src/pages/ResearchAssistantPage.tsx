import React, { useState, useEffect, useRef, useCallback } from "react";
import {
  BookOpen,
  MessageSquare,
  ShieldCheck,
  AlertCircle,
  FileSearch,
  Search,
  Clock,
  Layers,
  ExternalLink,
  Send,
  RefreshCw,
  FileText,
  CheckCircle2,
  Columns,
  Maximize2,
  Trash2,
} from "lucide-react";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Badge } from "../components/ui/Badge";
import { api, retrievalApi, assistantApi, ApiClientError } from "../api/client";
import {
  PaperItem,
  WorkspaceItem,
  RetrievalPassage,
  RetrievalDiagnostics,
  CitationItem,
  ConversationSummary,
  ResearchAssistantResponse,
  VerificationMode,
} from "../api/types";
import { PdfViewerModal } from "../components/library/PdfViewerModal";
import { setSelectedWorkspaceId as storeSelectedWorkspace } from "../lib/selectedWorkspace";

interface ResearchAssistantPageProps {
  onNavigate: (path: string) => void;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  is_abstention?: boolean;
  verification_mode?: VerificationMode;
  citations?: CitationItem[];
  rewritten_query?: string | null;
  timings?: {
    retrieval_ms: number;
    generation_ms: number;
    total_ms: number;
  };
  created_at: string;
}

function renderInlineTokens(
  text: string,
  citations: CitationItem[] | undefined,
  activeCitationId: string | null,
  onCitationClick: ((cit: CitationItem) => void) | undefined,
  isUser: boolean,
): React.ReactNode[] {
  const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])/g;
  const parts = text.split(tokenRegex);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          style={{
            fontFamily: "var(--font-mono)",
            fontSize: "0.92em",
            padding: "1px 5px",
            borderRadius: "4px",
            background: isUser
              ? "rgba(255,255,255,0.18)"
              : "var(--surface-sunken)",
          }}
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (/^\[\d+\]$/.test(part) && citations && onCitationClick) {
      const matched = citations.find((c) => c.citation_id === part);
      if (matched) {
        const isActive = activeCitationId === matched.citation_id;
        return (
          <button
            key={idx}
            type="button"
            onClick={() => onCitationClick(matched)}
            title={`${matched.paper_title || "Source"} (p.${matched.page_number})`}
            style={{
              display: "inline-flex",
              alignItems: "center",
              padding: "0 5px",
              margin: "0 2px",
              fontSize: "11px",
              fontWeight: 700,
              lineHeight: 1.5,
              borderRadius: "var(--r-sm)",
              border: "1px solid var(--hairline)",
              background: isActive
                ? "var(--blue-action)"
                : "var(--blue-surface)",
              color: isActive ? "#ffffff" : "var(--blue-on-surface)",
              cursor: "pointer",
              verticalAlign: "baseline",
            }}
          >
            {part}
          </button>
        );
      }
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

const FormattedMessageContent: React.FC<{
  content: string;
  citations?: CitationItem[];
  activeCitationId?: string | null;
  onCitationClick?: (cit: CitationItem) => void;
  isUser?: boolean;
}> = ({
  content,
  citations,
  activeCitationId = null,
  onCitationClick,
  isUser = false,
}) => {
  const lines = content.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let listItems: string[] = [];
  let listOrdered = false;
  let orderedStart = 1;
  let blockKey = 0;

  const flushList = () => {
    if (listItems.length === 0) return;
    if (listOrdered) {
      blocks.push(
        <ol
          key={`list-${blockKey++}`}
          start={orderedStart !== 1 ? orderedStart : undefined}
          style={{
            margin: "4px 0 6px 0",
            paddingLeft: "18px",
            display: "flex",
            flexDirection: "column",
            gap: "4px",
          }}
        >
          {listItems.map((item, idx) => (
            <li key={idx}>
              {renderInlineTokens(
                item,
                citations,
                activeCitationId,
                onCitationClick,
                isUser,
              )}
            </li>
          ))}
        </ol>,
      );
    } else {
      blocks.push(
        <ul
          key={`list-${blockKey++}`}
          style={{
            margin: "4px 0 6px 0",
            paddingLeft: "18px",
            display: "flex",
            flexDirection: "column",
            gap: "4px",
          }}
        >
          {listItems.map((item, idx) => (
            <li key={idx}>
              {renderInlineTokens(
                item,
                citations,
                activeCitationId,
                onCitationClick,
                isUser,
              )}
            </li>
          ))}
        </ul>,
      );
    }
    listItems = [];
    orderedStart = 1;
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    const bulletMatch = trimmed.match(/^[-*]\s+(.+)$/);
    const orderedMatch = trimmed.match(/^(\d+)[.)]\s+(.+)$/);

    if (bulletMatch) {
      if (listItems.length > 0 && listOrdered) flushList();
      listOrdered = false;
      listItems.push(bulletMatch[1]);
      continue;
    }
    if (orderedMatch) {
      if (listItems.length > 0 && !listOrdered) flushList();
      if (listItems.length === 0) {
        orderedStart = Math.max(1, parseInt(orderedMatch[1], 10));
      }
      listOrdered = true;
      listItems.push(orderedMatch[2]);
      continue;
    }

    flushList();
    if (!trimmed) continue;

    const headingMatch = trimmed.match(/^#{1,3}\s+(.+)$/);
    if (headingMatch) {
      blocks.push(
        <div
          key={`h-${blockKey++}`}
          style={{
            fontWeight: 700,
            fontSize: "13px",
            marginTop: "4px",
            marginBottom: "2px",
          }}
        >
          {renderInlineTokens(
            headingMatch[1],
            citations,
            activeCitationId,
            onCitationClick,
            isUser,
          )}
        </div>,
      );
    } else {
      blocks.push(
        <p
          key={`p-${blockKey++}`}
          style={{ margin: 0, color: "inherit", lineHeight: 1.6 }}
        >
          {renderInlineTokens(
            trimmed,
            citations,
            activeCitationId,
            onCitationClick,
            isUser,
          )}
        </p>,
      );
    }
  }
  flushList();

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "8px",
        wordBreak: "break-word",
        overflowWrap: "anywhere",
      }}
    >
      {blocks}
    </div>
  );
};

const CLAIM_CHECK_LABELS: Record<VerificationMode, string> = {
  verbatim: "Claim checks: Quoted word for word from the paper",
  "nli+numeric": "Claim checks: Semantic NLI + numeric/polarity",
  heuristic_fallback:
    "Claim checks: Heuristic fallback (not semantically verified)",
  mixed:
    "Claim checks: Mixed NLI and heuristic fallback (partial semantic verification)",
  not_applicable: "Claim checks: Not applicable (no claim verification ran)",
};

const SAVED_CONVERSATION_KEY = "researchmind_assistant_conv:";

const readSavedConversation = (workspaceId: string): string | null => {
  try {
    return sessionStorage.getItem(SAVED_CONVERSATION_KEY + workspaceId);
  } catch {
    return null; // Storage can be blocked by browser privacy settings
  }
};

const saveConversation = (workspaceId: string, convId: string | null) => {
  try {
    if (convId)
      sessionStorage.setItem(SAVED_CONVERSATION_KEY + workspaceId, convId);
    else sessionStorage.removeItem(SAVED_CONVERSATION_KEY + workspaceId);
  } catch {
    // Storage can be blocked by browser privacy settings
  }
};

export const ResearchAssistantPage: React.FC<ResearchAssistantPageProps> = ({
  onNavigate,
}) => {
  // Navigation tab
  const [activeTab, setActiveTab] = useState<"assistant" | "retrieval">(
    "assistant",
  );

  // Workspaces and ready papers state
  const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([]);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string>("");
  const [readyPapers, setReadyPapers] = useState<PaperItem[]>([]);
  const [selectedPaperIds, setSelectedPaperIds] = useState<string[]>([]);
  const [isLoadingPapers, setIsLoadingPapers] = useState<boolean>(false);
  const [readyPaperTotal, setReadyPaperTotal] = useState<number>(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState<number>(0);

  // Assistant Chat State
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<
    string | null
  >(null);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [assistantQuery, setAssistantQuery] = useState<string>("");
  const [assistantMode, setAssistantMode] = useState<
    "concise" | "detailed" | "comparison"
  >("concise");
  const [isSubmittingQuery, setIsSubmittingQuery] = useState<boolean>(false);
  const [assistantError, setAssistantError] = useState<string | null>(null);

  // Split Workspace: Left Pane Active Evidence / PDF state
  const [activeEvidencePaper, setActiveEvidencePaper] =
    useState<PaperItem | null>(null);
  const [activeEvidencePage, setActiveEvidencePage] = useState<number>(1);
  const [activeEvidencePageEnd, setActiveEvidencePageEnd] = useState<
    number | null
  >(null);
  const [activeEvidenceQuote, setActiveEvidenceQuote] = useState<string | null>(
    null,
  );
  const [activeEvidenceIsAbstention, setActiveEvidenceIsAbstention] =
    useState<boolean>(false);
  const [activeCitationId, setActiveCitationId] = useState<string | null>(null);
  const [evidenceNotice, setEvidenceNotice] = useState<string | null>(null);

  // Retrieval Inspection Mode state
  const [retrievalQuery, setRetrievalQuery] = useState<string>("");
  const [retrievalMode, setRetrievalMode] = useState<
    "hybrid" | "dense" | "sparse"
  >("hybrid");
  const [isSearchingRetrieval, setIsSearchingRetrieval] =
    useState<boolean>(false);
  const [retrievalError, setRetrievalError] = useState<string | null>(null);
  const [passages, setPassages] = useState<RetrievalPassage[] | null>(null);
  const [diagnostics, setDiagnostics] = useState<RetrievalDiagnostics | null>(
    null,
  );

  // PDF modal state (for full screen viewing)
  const [modalPaper, setModalPaper] = useState<PaperItem | null>(null);
  const [modalPage, setModalPage] = useState<number>(1);
  const [isPdfModalOpen, setIsPdfModalOpen] = useState<boolean>(false);

  // Race guard ref
  const activeReqIdRef = useRef<number>(0);
  const abortCtrlRef = useRef<AbortController | null>(null);
  const isSubmittingQueryRef = useRef<boolean>(false);
  const activeAssistantRequestRef = useRef<number>(0);
  const workspaceGenerationRef = useRef<number>(0);
  const conversationsRequestIdRef = useRef<number>(0);
  const activeConversationIdRef = useRef<string | null>(null);
  const messagesContainerRef = useRef<HTMLDivElement | null>(null);
  const evidenceRequestRef = useRef<number>(0);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  useEffect(() => {
    const el = messagesContainerRef.current;
    if (el && activeTab === "assistant") {
      el.scrollTop = el.scrollHeight;
    }
  }, [chatMessages, isSubmittingQuery, activeTab]);

  // Load workspaces on mount
  useEffect(() => {
    let isMounted = true;
    api
      .listAllWorkspaces()
      .then((wsList) => {
        if (!isMounted) return;
        setWorkspaces(wsList);
        if (wsList.length > 0) {
          const initialWsId =
            localStorage.getItem("researchmind_selected_workspace_id") ||
            localStorage.getItem("selected_workspace_id") ||
            wsList[0].id;
          const found = wsList.find((w) => w.id === initialWsId) || wsList[0];
          setSelectedWorkspaceId(found.id);
          // The top bar names the same workspace this page opened on.
          if (found.id !== initialWsId) storeSelectedWorkspace(found.id);
        }
      })
      .catch((err) => {
        if (!isMounted) return;
        setLoadError(err?.message || "Failed to load workspaces.");
      });
    return () => {
      isMounted = false;
    };
  }, [loadAttempt]);

  // Load ready papers & conversations when workspace changes
  useEffect(() => {
    if (!selectedWorkspaceId) return;

    workspaceGenerationRef.current++;
    const requestGeneration = workspaceGenerationRef.current;
    activeAssistantRequestRef.current++;
    if (abortCtrlRef.current) abortCtrlRef.current.abort();
    activeReqIdRef.current++;
    setIsSearchingRetrieval(false);
    isSubmittingQueryRef.current = false;
    setIsSubmittingQuery(false);

    // Invalidate stale search results upon workspace switch
    setPassages(null);
    setDiagnostics(null);
    setRetrievalError(null);
    setAssistantError(null);
    setConversations([]);
    setChatMessages([]);
    activeConversationIdRef.current = null;
    setActiveConversationId(null);
    const convListReqId = ++conversationsRequestIdRef.current;
    setActiveEvidencePaper(null);
    setActiveEvidencePageEnd(null);
    setActiveEvidenceQuote(null);
    setActiveEvidenceIsAbstention(false);
    setActiveCitationId(null);
    setEvidenceNotice(null);
    evidenceRequestRef.current++;
    setLoadError(null);

    let isMounted = true;
    setIsLoadingPapers(true);

    // Fetch papers
    api
      .listPapers(selectedWorkspaceId, { status: "ready", limit: 50 })
      .then((res) => {
        if (!isMounted) return;
        const papers = res.items || [];
        setReadyPapers(papers);
        setReadyPaperTotal(res.total_count ?? papers.length);
        setSelectedPaperIds(papers.map((p) => p.id));
        if (papers.length > 0) {
          setActiveEvidencePaper(papers[0]);
          setActiveEvidencePage(1);
        }
      })
      .catch((err) => {
        if (!isMounted) return;
        setLoadError(err?.message || "Failed to load papers.");
        setReadyPapers([]);
        setSelectedPaperIds([]);
      })
      .finally(() => {
        if (isMounted) setIsLoadingPapers(false);
      });

    // Fetch conversations
    assistantApi
      .listConversations(selectedWorkspaceId)
      .then((convs) => {
        if (
          !isMounted ||
          workspaceGenerationRef.current !== requestGeneration ||
          conversationsRequestIdRef.current !== convListReqId
        ) {
          return;
        }
        setConversations(convs);
        // A question sent before this list arrived owns the chat pane.
        if (!activeConversationIdRef.current && !isSubmittingQueryRef.current) {
          const savedConvId = readSavedConversation(selectedWorkspaceId);
          if (savedConvId && convs.some((c) => c.id === savedConvId)) {
            setActiveConversationId(savedConvId);
          }
        }
      })
      .catch((err) => {
        if (
          !isMounted ||
          workspaceGenerationRef.current !== requestGeneration ||
          conversationsRequestIdRef.current !== convListReqId
        ) {
          return;
        }
        console.error("Failed to load conversations", err);
        setAssistantError("Past conversations could not be loaded.");
        setConversations([]);
      });

    return () => {
      isMounted = false;
    };
  }, [selectedWorkspaceId, loadAttempt]);

  // Load conversation details when activeConversationId changes
  useEffect(() => {
    if (!activeConversationId) return;
    let isMounted = true;
    assistantApi
      .getConversation(activeConversationId)
      .then((detail) => {
        if (!isMounted) return;
        const formatted: ChatMessage[] = detail.messages.map((m) => ({
          id: m.id,
          role: m.role as "user" | "assistant",
          content: m.content,
          is_abstention: m.is_abstention,
          verification_mode: m.verification_mode ?? undefined,
          citations: m.citations,
          created_at: m.created_at,
        }));
        setChatMessages(formatted);
      })
      .catch((err) => {
        console.error("Failed to load conversation messages", err);
        if (isMounted)
          setAssistantError(
            "The messages of this conversation could not be loaded.",
          );
      });
    return () => {
      isMounted = false;
    };
  }, [activeConversationId]);

  const handleTogglePaper = (paperId: string) => {
    setSelectedPaperIds((prev) =>
      prev.includes(paperId)
        ? prev.filter((id) => id !== paperId)
        : [...prev, paperId],
    );
  };

  const handleSelectAll = () => {
    if (selectedPaperIds.length === readyPapers.length) {
      setSelectedPaperIds([]);
    } else {
      setSelectedPaperIds(readyPapers.map((p) => p.id));
    }
  };

  const handleWorkspaceChange = (workspaceId: string) => {
    if (workspaceId === selectedWorkspaceId) return;
    workspaceGenerationRef.current++;
    activeAssistantRequestRef.current++;
    isSubmittingQueryRef.current = false;
    setIsSubmittingQuery(false);
    setIsLoadingPapers(true);
    setReadyPapers([]);
    setSelectedPaperIds([]);
    setConversations([]);
    setSelectedWorkspaceId(workspaceId);
    storeSelectedWorkspace(workspaceId);
  };

  // Assistant QA Submission
  const handleSubmitAssistantQuery = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (isSubmittingQueryRef.current || isSubmittingQuery) return;
    if (isLoadingPapers) return;
    const cleanQuery = assistantQuery.trim();
    if (!cleanQuery) return;
    if (selectedPaperIds.length === 0) {
      setAssistantError("Please select at least one ready paper to query.");
      return;
    }

    isSubmittingQueryRef.current = true;
    const requestId = ++activeAssistantRequestRef.current;
    const requestGeneration = workspaceGenerationRef.current;
    const requestWorkspaceId = selectedWorkspaceId;
    const requestConversationId = activeConversationId;
    const requestPaperIds = [...selectedPaperIds];
    const ownsSlot = () =>
      activeAssistantRequestRef.current === requestId &&
      workspaceGenerationRef.current === requestGeneration;
    const ownsRequest = () =>
      ownsSlot() && activeConversationIdRef.current === requestConversationId;
    setAssistantError(null);
    setIsSubmittingQuery(true);

    // Optimistically show user message
    const tempUserMsg: ChatMessage = {
      id: `temp-${Date.now()}`,
      role: "user",
      content: cleanQuery,
      created_at: new Date().toISOString(),
    };
    setChatMessages((prev) => [...prev, tempUserMsg]);
    setAssistantQuery("");

    try {
      const resp: ResearchAssistantResponse = await assistantApi.query({
        workspace_id: requestWorkspaceId,
        query: cleanQuery,
        selected_paper_ids: requestPaperIds,
        mode: assistantMode,
        conversation_id: requestConversationId || undefined,
      });

      if (!ownsRequest()) return;
      if (!requestConversationId) {
        activeConversationIdRef.current = resp.conversation_id;
        setActiveConversationId(resp.conversation_id);
        saveConversation(requestWorkspaceId, resp.conversation_id);
        // Refresh conversations list
        const refreshConvReqId = ++conversationsRequestIdRef.current;
        assistantApi
          .listConversations(requestWorkspaceId)
          .then((convs) => {
            if (
              workspaceGenerationRef.current === requestGeneration &&
              conversationsRequestIdRef.current === refreshConvReqId
            ) {
              setConversations(convs);
            }
          })
          .catch((err) => {
            if (
              workspaceGenerationRef.current === requestGeneration &&
              conversationsRequestIdRef.current === refreshConvReqId
            ) {
              console.error("Failed to refresh conversations", err);
            }
          });
      }

      const assistantMsg: ChatMessage = {
        id: resp.message_id,
        role: "assistant",
        content: resp.answer,
        is_abstention: resp.is_abstention,
        verification_mode: resp.verification_mode,
        citations: resp.citations,
        rewritten_query: resp.rewritten_query,
        timings: resp.timings,
        created_at: new Date().toISOString(),
      };

      setChatMessages((prev) => [...prev, assistantMsg]);

      // If citations exist, activate first citation in the split viewer
      if (resp.citations && resp.citations.length > 0) {
        handleCitationClick(resp.citations[0], Boolean(resp.is_abstention));
      }
    } catch (err: any) {
      if (!ownsRequest()) return;
      // Nothing was saved: take the unsent message back and return the question to the input.
      setChatMessages((prev) => prev.filter((m) => m.id !== tempUserMsg.id));
      setAssistantQuery(cleanQuery);
      if (err instanceof ApiClientError) {
        setAssistantError(`${err.code}: ${err.message}`);
      } else {
        setAssistantError(
          err?.message || "Failed to query research assistant.",
        );
      }
    } finally {
      if (ownsSlot()) {
        isSubmittingQueryRef.current = false;
        setIsSubmittingQuery(false);
      }
    }
  };

  // Citation marker jump to split PDF viewer
  const handleCitationClick = async (
    cit: CitationItem,
    isAbstention: boolean = false,
  ) => {
    const requestId = ++evidenceRequestRef.current;
    setEvidenceNotice(null);
    setActiveCitationId(cit.citation_id);
    setActiveEvidenceQuote(cit.exact_quote);
    setActiveEvidencePage(cit.page_number);
    setActiveEvidencePageEnd(
      cit.page_end && cit.page_end > cit.page_number ? cit.page_end : null,
    );
    setActiveEvidenceIsAbstention(isAbstention);

    const paper = readyPapers.find((p) => p.id === cit.paper_id);
    if (paper) {
      setActiveEvidencePaper(paper);
      return;
    }

    // The quote must never sit above another paper's PDF, so clear the viewer first. The paper may
    // still exist outside this list (more than 50 papers, or being reprocessed).
    setActiveEvidencePaper(null);
    setEvidenceNotice("Loading the cited paper...");
    try {
      const cited = await api.getPaper(cit.paper_id);
      if (evidenceRequestRef.current !== requestId) return;
      setActiveEvidencePaper(cited);
      setEvidenceNotice(null);
    } catch (err) {
      if (evidenceRequestRef.current !== requestId) return;
      setEvidenceNotice(
        err instanceof ApiClientError && err.statusCode === 404
          ? "The cited paper is no longer available in this workspace. Its saved quote is shown above."
          : "The cited paper could not be loaded. Click the citation to try again.",
      );
    }
  };

  const handleSelectConversation = (convId: string | null) => {
    setActiveConversationId(convId);
    saveConversation(selectedWorkspaceId, convId);
    setChatMessages([]);
    setAssistantError(null);
  };

  const handleDeleteConversation = async (
    convId: string,
    e: React.MouseEvent,
  ) => {
    e.stopPropagation();
    if (!window.confirm("Delete this conversation?")) return;
    try {
      await assistantApi.deleteConversation(convId);
      setConversations((prev) => prev.filter((c) => c.id !== convId));
      if (activeConversationId === convId) {
        handleSelectConversation(null);
      }
    } catch (err) {
      console.error("Failed to delete conversation", err);
      setAssistantError("The conversation could not be deleted.");
    }
  };

  // Retrieval search handler
  const handleRetrievalSearch = useCallback(
    async (e?: React.FormEvent) => {
      if (e) e.preventDefault();
      if (isLoadingPapers) return;
      const trimmedQuery = retrievalQuery.trim();
      if (!trimmedQuery) {
        setRetrievalError("Please enter a search query.");
        return;
      }
      if (selectedPaperIds.length === 0) {
        setRetrievalError(
          "Please select at least one ready paper to search across.",
        );
        return;
      }

      if (abortCtrlRef.current) abortCtrlRef.current.abort();
      const controller = new AbortController();
      abortCtrlRef.current = controller;

      const currentReqId = ++activeReqIdRef.current;
      setIsSearchingRetrieval(true);
      setRetrievalError(null);

      try {
        const response = await retrievalApi.query(
          {
            workspace_id: selectedWorkspaceId,
            query: trimmedQuery,
            selected_paper_ids: selectedPaperIds,
            mode: retrievalMode,
            top_k: 20,
          },
          controller.signal,
        );

        if (activeReqIdRef.current !== currentReqId) return;
        setPassages(response.data.passages);
        setDiagnostics(response.data.diagnostics);
      } catch (err: any) {
        if (err?.name === "AbortError") return;
        if (activeReqIdRef.current === currentReqId) {
          if (err instanceof ApiClientError) {
            setRetrievalError(`${err.code}: ${err.message}`);
          } else {
            setRetrievalError(
              err?.message || "An unexpected error occurred during retrieval.",
            );
          }
          setPassages(null);
          setDiagnostics(null);
        }
      } finally {
        if (activeReqIdRef.current === currentReqId) {
          setIsSearchingRetrieval(false);
        }
      }
    },
    [
      retrievalQuery,
      selectedWorkspaceId,
      selectedPaperIds,
      retrievalMode,
      isLoadingPapers,
    ],
  );

  const handleOpenPdfModal = (paper: PaperItem, pageNumber: number) => {
    setModalPaper(paper);
    setModalPage(pageNumber);
    setIsPdfModalOpen(true);
  };

  return (
    <div
      style={{
        maxWidth: "1280px",
        margin: "0 auto",
        padding: "16px 0 48px 0",
        display: "flex",
        flexDirection: "column",
        gap: "24px",
      }}
    >
      {/* Header */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          flexWrap: "wrap",
          gap: "16px",
        }}
      >
        <div>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "10px",
              marginBottom: "8px",
            }}
          >
            <h1
              style={{
                fontSize: "28px",
                fontWeight: 700,
                margin: 0,
                color: "var(--text-primary)",
              }}
            >
              Research Assistant
            </h1>
            <Badge variant="info">Grounded Answers</Badge>
          </div>
          <p
            style={{
              color: "var(--text-secondary)",
              fontSize: "15px",
              margin: 0,
              maxWidth: "760px",
              lineHeight: 1.5,
            }}
          >
            Evidence-grounded conversational synthesis over selected research
            documents with split PDF viewing, verifiable claim citations, and
            calibrated honest abstention.
          </p>
        </div>
        <div
          style={{
            display: "flex",
            gap: "10px",
            alignItems: "center",
            flexWrap: "wrap",
            maxWidth: "100%",
          }}
        >
          {/* Workspace select */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "8px",
              minWidth: 0,
              maxWidth: "100%",
            }}
          >
            <label
              htmlFor="assistant-ws-select"
              style={{
                fontSize: "12px",
                fontWeight: 500,
                color: "var(--text-secondary)",
                flexShrink: 0,
              }}
            >
              Workspace:
            </label>
            <select
              id="assistant-ws-select"
              aria-label="Workspace"
              value={selectedWorkspaceId}
              onChange={(e) => handleWorkspaceChange(e.target.value)}
              style={{
                fontSize: "13px",
                padding: "6px 12px",
                borderRadius: "var(--r-md)",
                border: "1px solid var(--hairline)",
                background: "var(--surface)",
                color: "var(--text-primary)",
                maxWidth: "240px",
                minWidth: 0,
              }}
            >
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name} ({ws.ready_count} ready)
                </option>
              ))}
            </select>
          </div>
          <Button variant="ink" onClick={() => onNavigate("/library")}>
            <BookOpen size={16} />
            <span>Paper Library</span>
          </Button>
        </div>
      </div>

      {/* Capabilities Grid (Preserved for compatibility and user overview) */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
          gap: "16px",
        }}
      >
        <Card elevation={1}>
          <div
            style={{ display: "flex", gap: "12px", alignItems: "flex-start" }}
          >
            <div
              style={{
                width: "36px",
                height: "36px",
                borderRadius: "var(--r-md)",
                background: "var(--blue-surface)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: "var(--blue-action)",
                flexShrink: 0,
              }}
            >
              <MessageSquare size={20} />
            </div>
            <div>
              <h2
                style={{
                  fontSize: "16px",
                  fontWeight: 600,
                  margin: "0 0 6px 0",
                  color: "var(--text-primary)",
                }}
              >
                Conversational Grounding
              </h2>
              <p
                style={{
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                  margin: 0,
                  lineHeight: 1.5,
                }}
              >
                Ask complex research questions with strict answer grounding.
                Cited claims link to a quote from the source passage and its
                page number.
              </p>
            </div>
          </div>
        </Card>

        <Card elevation={1}>
          <div
            style={{ display: "flex", gap: "12px", alignItems: "flex-start" }}
          >
            <div
              style={{
                width: "36px",
                height: "36px",
                borderRadius: "var(--r-md)",
                background: "var(--surface-soft)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: "var(--text-primary)",
                flexShrink: 0,
              }}
            >
              <FileSearch size={20} />
            </div>
            <div>
              <h2
                style={{
                  fontSize: "16px",
                  fontWeight: 600,
                  margin: "0 0 6px 0",
                  color: "var(--text-primary)",
                }}
              >
                Split PDF & Evidence Drawer
              </h2>
              <p
                style={{
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                  margin: 0,
                  lineHeight: 1.5,
                }}
              >
                Chat next to an integrated PDF viewer. Clicking a citation opens
                the cited page and shows the supporting quote above it.
              </p>
            </div>
          </div>
        </Card>

        <Card elevation={1}>
          <div
            style={{ display: "flex", gap: "12px", alignItems: "flex-start" }}
          >
            <div
              style={{
                width: "36px",
                height: "36px",
                borderRadius: "var(--r-md)",
                background: "var(--green-surface, rgba(52, 199, 89, 0.12))",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: "var(--green-text, #248a3d)",
                flexShrink: 0,
              }}
            >
              <ShieldCheck size={20} />
            </div>
            <div>
              <h2
                style={{
                  fontSize: "16px",
                  fontWeight: 600,
                  margin: "0 0 6px 0",
                  color: "var(--text-primary)",
                }}
              >
                Explicit Abstention
              </h2>
              <p
                style={{
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                  margin: 0,
                  lineHeight: 1.5,
                }}
              >
                If the selected papers do not contain enough evidence for a
                question, the assistant says so instead of answering.
              </p>
            </div>
          </div>
        </Card>
      </div>

      {/* Scope Selector Bar */}
      <div
        style={{
          padding: "12px 16px",
          background: "var(--surface-sunken)",
          borderRadius: "var(--r-lg)",
          border: "1px solid var(--hairline)",
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: "8px",
          }}
        >
          <span
            style={{
              fontSize: "13px",
              fontWeight: 600,
              color: "var(--text-primary)",
            }}
          >
            Selected Scope ({selectedPaperIds.length} of {readyPapers.length}{" "}
            ready papers):
          </span>
          {readyPapers.length > 0 && (
            <button
              type="button"
              onClick={handleSelectAll}
              style={{
                fontSize: "12px",
                color: "var(--blue-action)",
                background: "none",
                border: "none",
                cursor: "pointer",
                padding: 0,
                textDecoration: "underline",
              }}
            >
              {selectedPaperIds.length === readyPapers.length
                ? "Deselect All"
                : "Select All"}
            </button>
          )}
        </div>

        {loadError ? (
          <div
            role="alert"
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              fontSize: "13px",
              color: "var(--red-text)",
            }}
          >
            <span>{loadError}</span>
            <Button
              variant="soft"
              size="sm"
              onClick={() => {
                setLoadError(null);
                setLoadAttempt((attempt) => attempt + 1);
              }}
            >
              Retry
            </Button>
          </div>
        ) : isLoadingPapers ? (
          <p
            style={{
              fontSize: "13px",
              color: "var(--text-secondary)",
              margin: 0,
            }}
          >
            Loading ready papers...
          </p>
        ) : readyPapers.length === 0 ? (
          <p
            style={{
              fontSize: "13px",
              color: "var(--text-secondary)",
              margin: 0,
            }}
          >
            No ready papers found in this workspace. Upload and process papers
            in the Library first.
          </p>
        ) : (
          <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
            {readyPapers.map((paper) => {
              const isChecked = selectedPaperIds.includes(paper.id);
              return (
                <label
                  key={paper.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "6px",
                    padding: "4px 10px",
                    borderRadius: "var(--r-md)",
                    fontSize: "12px",
                    cursor: "pointer",
                    background: isChecked
                      ? "var(--blue-surface)"
                      : "var(--surface)",
                    border: `1px solid ${isChecked ? "var(--blue-action)" : "var(--hairline)"}`,
                    color: isChecked
                      ? "var(--blue-action)"
                      : "var(--text-primary)",
                    userSelect: "none",
                  }}
                >
                  <input
                    type="checkbox"
                    checked={isChecked}
                    onChange={() => handleTogglePaper(paper.id)}
                    style={{ cursor: "pointer" }}
                  />
                  <span
                    style={{
                      maxWidth: "220px",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {paper.title || paper.original_filename}
                  </span>
                </label>
              );
            })}
          </div>
        )}
      </div>

      {readyPaperTotal > readyPapers.length && readyPapers.length > 0 && (
        <p
          role="status"
          style={{
            fontSize: "12px",
            color: "var(--text-secondary)",
            margin: "-12px 0 0 0",
          }}
        >
          Showing the first {readyPapers.length} of {readyPaperTotal} ready
          papers. One question can cover at most 50 papers.
        </p>
      )}

      {/* Tabs Header */}
      <div
        style={{
          display: "flex",
          gap: "8px",
          flexWrap: "wrap",
          borderBottom: "1px solid var(--hairline)",
          paddingBottom: "8px",
        }}
      >
        <Button
          variant={activeTab === "assistant" ? "blue" : "ghost"}
          size="sm"
          aria-pressed={activeTab === "assistant"}
          onClick={() => setActiveTab("assistant")}
        >
          <Columns size={16} />
          <span>Grounded Assistant Workspace</span>
        </Button>
        <Button
          variant={activeTab === "retrieval" ? "blue" : "ghost"}
          size="sm"
          aria-pressed={activeTab === "retrieval"}
          onClick={() => setActiveTab("retrieval")}
        >
          <Layers size={16} />
          <span>Retrieval Engine Inspection</span>
        </Button>
      </div>

      {/* TAB 1: Grounded Assistant Split Workspace */}
      {activeTab === "assistant" && (
        <div className="assistant-split-grid">
          {/* LEFT PANE: Split Evidence & PDF Viewer */}
          <Card
            elevation={2}
            className="assistant-pane assistant-pane--evidence"
            style={{
              border: "1px solid var(--hairline-strong, #d1d5db)",
            }}
          >
            {/* Viewer Header */}
            <div
              style={{
                padding: "12px 16px",
                borderBottom: "1px solid var(--hairline)",
                background: "var(--surface-sunken)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "8px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  minWidth: 0,
                  flex: "1 1 180px",
                  overflow: "hidden",
                }}
              >
                <FileText
                  size={18}
                  color="var(--blue-action)"
                  style={{ flexShrink: 0 }}
                />
                <span
                  style={{
                    fontSize: "13px",
                    fontWeight: 600,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                    minWidth: 0,
                  }}
                >
                  {activeEvidencePaper
                    ? activeEvidencePaper.title ||
                      activeEvidencePaper.original_filename
                    : "Select Paper"}
                </span>
                {activeCitationId && (
                  <Badge
                    variant="info"
                    style={{ whiteSpace: "nowrap", flexShrink: 0 }}
                  >
                    Active {activeCitationId}
                  </Badge>
                )}
              </div>

              <div
                style={{ display: "flex", alignItems: "center", gap: "6px" }}
              >
                {activeEvidencePaper && (
                  <Button
                    variant="soft"
                    size="sm"
                    onClick={() =>
                      handleOpenPdfModal(
                        activeEvidencePaper,
                        activeEvidencePage,
                      )
                    }
                    aria-label="Maximize viewer"
                  >
                    <Maximize2 size={13} />
                    <span>Popout</span>
                  </Button>
                )}
              </div>
            </div>

            {/* Paper & Page Selector */}
            <div
              style={{
                padding: "8px 16px",
                borderBottom: "1px solid var(--hairline)",
                background: "var(--surface)",
                display: "flex",
                gap: "10px",
                alignItems: "center",
                flexWrap: "wrap",
              }}
            >
              <select
                aria-label="Evidence paper"
                value={activeEvidencePaper?.id || ""}
                onChange={(e) => {
                  const p = readyPapers.find(
                    (item) => item.id === e.target.value,
                  );
                  if (p) {
                    evidenceRequestRef.current++;
                    setEvidenceNotice(null);
                    setActiveEvidencePaper(p);
                    setActiveEvidencePage(1);
                    setActiveEvidencePageEnd(null);
                    setActiveEvidenceQuote(null);
                    setActiveEvidenceIsAbstention(false);
                    setActiveCitationId(null);
                  }
                }}
                style={{
                  fontSize: "12px",
                  padding: "4px 8px",
                  borderRadius: "var(--r-md)",
                  border: "1px solid var(--hairline)",
                  background: "var(--surface)",
                  color: "var(--text-primary)",
                  maxWidth: "200px",
                }}
              >
                {!readyPapers.some((p) => p.id === activeEvidencePaper?.id) && (
                  <option value={activeEvidencePaper?.id || ""} disabled>
                    {activeEvidencePaper
                      ? activeEvidencePaper.title ||
                        activeEvidencePaper.original_filename
                      : "Select a paper"}
                  </option>
                )}
                {readyPapers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title || p.original_filename}
                  </option>
                ))}
              </select>

              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "4px",
                  fontSize: "12px",
                }}
              >
                <span aria-hidden="true">Page:</span>
                <input
                  aria-label="Evidence page"
                  type="number"
                  min={1}
                  max={activeEvidencePaper?.page_count || 100}
                  value={activeEvidencePage}
                  onChange={(e) =>
                    setActiveEvidencePage(
                      Math.max(1, parseInt(e.target.value) || 1),
                    )
                  }
                  style={{
                    width: "48px",
                    padding: "3px 6px",
                    fontSize: "12px",
                    borderRadius: "var(--r-md)",
                    border: "1px solid var(--hairline)",
                    textAlign: "center",
                  }}
                />
                {activeEvidencePaper?.page_count && (
                  <span style={{ color: "var(--text-muted)" }}>
                    / {activeEvidencePaper.page_count}
                  </span>
                )}
              </div>
            </div>

            {/* Cited Quote Callout Banner (if citation clicked) */}
            {activeEvidenceQuote && (
              <div
                data-testid="evidence-quote-banner"
                style={{
                  padding: "10px 16px",
                  background: activeEvidenceIsAbstention
                    ? "rgba(255, 149, 0, 0.12)"
                    : "var(--blue-surface)",
                  borderBottom: "1px solid var(--hairline)",
                  fontSize: "12px",
                  color: "var(--text-primary)",
                  lineHeight: 1.5,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "6px",
                    marginBottom: "4px",
                  }}
                >
                  {activeEvidenceIsAbstention ? (
                    <AlertCircle size={14} color="#b25000" />
                  ) : (
                    <CheckCircle2 size={14} color="var(--blue-action)" />
                  )}
                  <strong
                    style={{
                      color: activeEvidenceIsAbstention
                        ? "#b25000"
                        : "var(--blue-action)",
                    }}
                  >
                    {activeEvidenceIsAbstention
                      ? "Closest Retrieved Passage — Not Supporting Answer"
                      : "Supporting Citation Quote"}{" "}
                    (
                    {activeEvidencePageEnd &&
                    activeEvidencePageEnd > activeEvidencePage
                      ? `Pages ${activeEvidencePage}–${activeEvidencePageEnd}`
                      : `Page ${activeEvidencePage}`}
                    ):
                  </strong>
                </div>
                <p
                  style={{
                    margin: 0,
                    fontStyle: "italic",
                    fontFamily: "var(--font-mono, monospace)",
                  }}
                >
                  "{activeEvidenceQuote}"
                </p>
              </div>
            )}

            {/* Embedded Iframe Preview */}
            <div
              style={{
                flex: 1,
                position: "relative",
                background: "var(--surface-soft)",
              }}
            >
              {activeEvidencePaper ? (
                <iframe
                  key={`${activeEvidencePaper.id}-page-${activeEvidencePage}`}
                  src={`${api.getPaperFileUrl(activeEvidencePaper.id)}#page=${activeEvidencePage}`}
                  title={activeEvidencePaper.original_filename}
                  style={{
                    width: "100%",
                    height: "100%",
                    border: "none",
                  }}
                />
              ) : (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    height: "100%",
                    color: "var(--text-muted)",
                    fontSize: "13px",
                  }}
                >
                  {evidenceNotice ??
                    "Select a paper above or click a citation marker in chat to inspect evidence."}
                </div>
              )}
            </div>
          </Card>

          {/* RIGHT PANE: Conversational Research Chat */}
          <Card
            elevation={2}
            className="assistant-pane assistant-pane--chat"
            style={{
              border: "1px solid var(--hairline-strong, #d1d5db)",
            }}
          >
            {/* Conversation Header & Threads */}
            <div
              style={{
                padding: "12px 16px",
                borderBottom: "1px solid var(--hairline)",
                background: "var(--surface-sunken)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "8px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  minWidth: 0,
                }}
              >
                <MessageSquare
                  size={18}
                  color="var(--blue-action)"
                  style={{ flexShrink: 0 }}
                />
                <span
                  style={{
                    fontSize: "14px",
                    fontWeight: 600,
                    color: "var(--text-primary)",
                  }}
                >
                  Grounded Research Chat
                </span>
              </div>

              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  minWidth: 0,
                  maxWidth: "100%",
                }}
              >
                {conversations.length > 0 && (
                  <select
                    aria-label="Conversation"
                    value={activeConversationId || ""}
                    onChange={(e) =>
                      handleSelectConversation(e.target.value || null)
                    }
                    style={{
                      fontSize: "12px",
                      padding: "4px 8px",
                      borderRadius: "var(--r-md)",
                      border: "1px solid var(--hairline)",
                      background: "var(--surface)",
                      maxWidth: "180px",
                    }}
                  >
                    <option value="">New Conversation</option>
                    {conversations.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.title}
                      </option>
                    ))}
                  </select>
                )}
                {activeConversationId && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={(e) =>
                      handleDeleteConversation(activeConversationId, e)
                    }
                    aria-label="Delete conversation"
                    style={{ padding: "4px" }}
                  >
                    <Trash2 size={14} color="var(--red-text, #d70015)" />
                  </Button>
                )}
              </div>
            </div>

            {/* Error Banner */}
            {assistantError && (
              <div
                role="alert"
                style={{
                  margin: "12px 16px 0 16px",
                  padding: "10px 14px",
                  borderRadius: "var(--r-md)",
                  background: "rgba(255, 59, 48, 0.08)",
                  border: "1px solid var(--red-border, #ff3b30)",
                  color: "var(--red-text, #d70015)",
                  fontSize: "12px",
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                }}
              >
                <AlertCircle size={15} />
                <span>{assistantError}</span>
              </div>
            )}

            {/* Messages Scroll Area */}
            <div
              ref={messagesContainerRef}
              role="log"
              aria-label="Chat messages"
              tabIndex={0}
              style={{
                flex: 1,
                minHeight: 0,
                overflowY: "auto",
                padding: "16px",
                display: "flex",
                flexDirection: "column",
                gap: "16px",
              }}
            >
              {chatMessages.length === 0 ? (
                <div
                  style={{
                    textAlign: "center",
                    padding: "48px 16px",
                    color: "var(--text-secondary)",
                  }}
                >
                  <MessageSquare
                    size={32}
                    style={{ margin: "0 auto 12px auto", opacity: 0.4 }}
                  />
                  <h3
                    style={{
                      fontSize: "15px",
                      fontWeight: 600,
                      margin: "0 0 6px 0",
                      color: "var(--text-primary)",
                    }}
                  >
                    Ask a Research Question
                  </h3>
                  <p
                    style={{
                      fontSize: "13px",
                      margin: 0,
                      maxWidth: "340px",
                      lineHeight: 1.5,
                    }}
                  >
                    Inquire about methodologies, findings, model architectures,
                    or empirical results. Every answer is grounded in your
                    selected papers with verifiable citations.
                  </p>
                </div>
              ) : (
                chatMessages.map((msg) => (
                  <div
                    key={msg.id}
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      alignItems:
                        msg.role === "user" ? "flex-end" : "flex-start",
                      gap: "6px",
                    }}
                  >
                    {/* Role Header */}
                    <span
                      style={{ fontSize: "11px", color: "var(--text-muted)" }}
                    >
                      {msg.role === "user" ? "You" : "ResearchMind AI"} •{" "}
                      {new Date(msg.created_at).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>

                    {/* Message Bubble */}
                    <div
                      data-testid={`chat-message-${msg.role}`}
                      style={{
                        maxWidth: "88%",
                        padding: "12px 16px",
                        borderRadius: "var(--r-lg)",
                        fontSize: "13px",
                        lineHeight: 1.6,
                        background:
                          msg.role === "user"
                            ? "var(--blue-action)"
                            : "var(--surface)",
                        color:
                          msg.role === "user"
                            ? "#ffffff"
                            : "var(--text-primary)",
                        border:
                          msg.role === "user"
                            ? "none"
                            : "1px solid var(--hairline)",
                        boxShadow: "0 1px 3px rgba(0,0,0,0.04)",
                      }}
                    >
                      {/* Rewritten Query note if present */}
                      {msg.rewritten_query && (
                        <div
                          style={{
                            fontSize: "11px",
                            color: "var(--text-muted)",
                            marginBottom: "8px",
                            fontStyle: "italic",
                          }}
                        >
                          Expanded focus: "{msg.rewritten_query}"
                        </div>
                      )}

                      {/* Honest Abstention Banner */}
                      {msg.is_abstention && (
                        <div
                          style={{
                            marginBottom: "10px",
                            padding: "8px 12px",
                            borderRadius: "var(--r-md)",
                            background: "rgba(255, 149, 0, 0.12)",
                            border: "1px solid rgba(255, 149, 0, 0.4)",
                            color: "#b25000",
                            fontWeight: 600,
                            fontSize: "12px",
                            display: "flex",
                            alignItems: "center",
                            gap: "6px",
                          }}
                        >
                          <AlertCircle size={14} />
                          <span>
                            Honest Abstention: Evidence is insufficient in the
                            selected sources.
                          </span>
                        </div>
                      )}

                      <FormattedMessageContent
                        content={msg.content}
                        citations={msg.citations}
                        activeCitationId={activeCitationId}
                        onCitationClick={(cit) =>
                          handleCitationClick(cit, Boolean(msg.is_abstention))
                        }
                        isUser={msg.role === "user"}
                      />

                      {msg.role === "assistant" && msg.verification_mode && (
                        <div
                          data-testid="verification-mode-badge"
                          style={{
                            marginTop: "8px",
                            fontSize: "11px",
                            color:
                              msg.verification_mode === "heuristic_fallback" ||
                              msg.verification_mode === "mixed"
                                ? "var(--amber, #9a6700)"
                                : "var(--text-secondary)",
                            fontWeight: 500,
                          }}
                        >
                          {CLAIM_CHECK_LABELS[msg.verification_mode]}
                        </div>
                      )}

                      {/* Citations Row */}
                      {msg.citations && msg.citations.length > 0 && (
                        <div
                          style={{
                            marginTop: "12px",
                            paddingTop: "10px",
                            borderTop: "1px solid var(--hairline)",
                            display: "flex",
                            flexDirection: "column",
                            gap: "6px",
                          }}
                        >
                          <span
                            style={{
                              fontSize: "11px",
                              fontWeight: 600,
                              color: msg.is_abstention
                                ? "#b25000"
                                : "var(--text-secondary)",
                            }}
                          >
                            {msg.is_abstention
                              ? "Closest Retrieved Evidence (insufficient to answer):"
                              : "Citations & Evidence Links:"}
                          </span>
                          <div
                            style={{
                              display: "flex",
                              flexWrap: "wrap",
                              gap: "6px",
                            }}
                          >
                            {msg.citations.map((c) => (
                              <button
                                key={c.citation_id}
                                type="button"
                                onClick={() =>
                                  handleCitationClick(
                                    c,
                                    Boolean(msg.is_abstention),
                                  )
                                }
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: "4px",
                                  padding: "3px 8px",
                                  fontSize: "11px",
                                  maxWidth: "100%",
                                  textAlign: "left",
                                  borderRadius: "var(--r-sm)",
                                  background:
                                    activeCitationId === c.citation_id
                                      ? "var(--blue-action)"
                                      : "var(--surface-soft)",
                                  color:
                                    activeCitationId === c.citation_id
                                      ? "#ffffff"
                                      : "var(--blue-action)",
                                  border: "1px solid var(--hairline)",
                                  cursor: "pointer",
                                }}
                              >
                                <strong style={{ flexShrink: 0 }}>
                                  {c.citation_id}
                                </strong>
                                <span
                                  style={{
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                    minWidth: 0,
                                  }}
                                >
                                  {c.paper_title || "Source"} (p.{c.page_number}
                                  {c.page_end && c.page_end > c.page_number
                                    ? `–${c.page_end}`
                                    : ""}
                                  )
                                </span>
                              </button>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                ))
              )}
              {isSubmittingQuery && (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                    color: "var(--text-secondary)",
                    fontSize: "12px",
                  }}
                >
                  <RefreshCw size={14} className="animate-spin" />
                  <span>
                    Synthesizing grounded response with citation verification...
                  </span>
                </div>
              )}
            </div>

            {/* Input Form */}
            <form
              onSubmit={handleSubmitAssistantQuery}
              style={{
                flexShrink: 0,
                padding: "12px 16px",
                borderTop: "1px solid var(--hairline)",
                background: "var(--surface)",
                display: "flex",
                flexDirection: "column",
                gap: "8px",
              }}
            >
              <div
                style={{
                  display: "flex",
                  gap: "8px",
                  alignItems: "center",
                  flexWrap: "wrap",
                }}
              >
                <span
                  style={{ fontSize: "11px", color: "var(--text-secondary)" }}
                >
                  Depth Mode:
                </span>
                {(["concise", "detailed", "comparison"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    aria-pressed={assistantMode === m}
                    onClick={() => setAssistantMode(m)}
                    style={{
                      fontSize: "11px",
                      padding: "2px 8px",
                      borderRadius: "var(--r-sm)",
                      border: "1px solid var(--hairline)",
                      background:
                        assistantMode === m
                          ? "var(--blue-surface)"
                          : "var(--surface)",
                      color:
                        assistantMode === m
                          ? "var(--blue-action)"
                          : "var(--text-secondary)",
                      cursor: "pointer",
                      textTransform: "capitalize",
                    }}
                  >
                    {m}
                  </button>
                ))}
              </div>

              <div style={{ display: "flex", gap: "8px", minWidth: 0 }}>
                <input
                  type="text"
                  aria-label="Research question"
                  maxLength={2000}
                  value={assistantQuery}
                  onChange={(e) => setAssistantQuery(e.target.value)}
                  placeholder="Ask a grounded question across selected papers..."
                  disabled={
                    isLoadingPapers ||
                    isSubmittingQuery ||
                    selectedPaperIds.length === 0
                  }
                  style={{
                    flex: 1,
                    minWidth: 0,
                    padding: "10px 14px",
                    fontSize: "13px",
                    borderRadius: "var(--r-md)",
                    border: "1px solid var(--hairline)",
                    background: "var(--surface)",
                    color: "var(--text-primary)",
                    outline: "none",
                  }}
                />
                <Button
                  variant="blue"
                  type="submit"
                  disabled={
                    isLoadingPapers ||
                    isSubmittingQuery ||
                    !assistantQuery.trim() ||
                    selectedPaperIds.length === 0
                  }
                >
                  <Send size={15} />
                  <span>Ask</span>
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}

      {/* TAB 2: Phase 6 Evidence Retrieval Inspector Slice */}
      {activeTab === "retrieval" && (
        <Card
          elevation={2}
          style={{
            padding: "24px",
            display: "flex",
            flexDirection: "column",
            gap: "20px",
            border: "1px solid var(--hairline-strong, #d1d5db)",
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "12px",
            }}
          >
            <div>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  marginBottom: "4px",
                }}
              >
                <Layers size={18} color="var(--blue-action)" />
                <h3
                  style={{
                    fontSize: "17px",
                    fontWeight: 600,
                    margin: 0,
                    color: "var(--text-primary)",
                  }}
                >
                  Evidence Retrieval Inspection
                </h3>
                <Badge variant="info">Hybrid search</Badge>
              </div>
              <p
                style={{
                  fontSize: "13px",
                  color: "var(--text-secondary)",
                  margin: 0,
                }}
              >
                Search across selected ready documents using dense embeddings
                (FAISS FlatIP), sparse keywords (BM25), or reciprocal-rank
                fusion.
              </p>
            </div>
          </div>

          {/* Query Input Bar */}
          <form
            onSubmit={handleRetrievalSearch}
            style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}
          >
            <div style={{ flex: "1 1 300px", position: "relative" }}>
              <input
                type="text"
                aria-label="Evidence search query"
                maxLength={2000}
                value={retrievalQuery}
                onChange={(e) => setRetrievalQuery(e.target.value)}
                placeholder="Search literature evidence (e.g. self-attention complexity, fault-tolerance threshold)..."
                style={{
                  width: "100%",
                  padding: "10px 14px",
                  fontSize: "14px",
                  borderRadius: "var(--r-md)",
                  border: "1px solid var(--hairline)",
                  background: "var(--surface)",
                  color: "var(--text-primary)",
                  outline: "none",
                  boxSizing: "border-box",
                }}
              />
            </div>

            {/* Mode Selector */}
            <select
              aria-label="Retrieval mode"
              value={retrievalMode}
              onChange={(e) => setRetrievalMode(e.target.value as any)}
              style={{
                padding: "10px 12px",
                fontSize: "13px",
                borderRadius: "var(--r-md)",
                border: "1px solid var(--hairline)",
                background: "var(--surface)",
                color: "var(--text-primary)",
                cursor: "pointer",
              }}
            >
              <option value="hybrid">Hybrid (RRF k=60)</option>
              <option value="dense">Dense Only (FAISS)</option>
              <option value="sparse">Sparse Only (BM25)</option>
            </select>

            <Button
              variant="blue"
              type="submit"
              disabled={
                isLoadingPapers ||
                isSearchingRetrieval ||
                selectedPaperIds.length === 0
              }
            >
              <Search size={16} />
              <span>
                {isSearchingRetrieval ? "Searching..." : "Retrieve Evidence"}
              </span>
            </Button>
          </form>

          {/* Error Alert */}
          {retrievalError && (
            <div
              role="alert"
              style={{
                padding: "12px 16px",
                borderRadius: "var(--r-md)",
                background: "rgba(255, 59, 48, 0.08)",
                border: "1px solid var(--red-border, #ff3b30)",
                color: "var(--red-text, #d70015)",
                fontSize: "13px",
                display: "flex",
                alignItems: "center",
                gap: "8px",
              }}
            >
              <AlertCircle size={16} />
              <span>{retrievalError}</span>
            </div>
          )}

          {/* Diagnostics Bar */}
          {diagnostics && (
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "10px 16px",
                background: "var(--surface-soft)",
                borderRadius: "var(--r-md)",
                fontSize: "12px",
                color: "var(--text-secondary)",
                flexWrap: "wrap",
                gap: "12px",
              }}
            >
              <div style={{ display: "flex", gap: "16px", flexWrap: "wrap" }}>
                <span>
                  <strong>Mode:</strong> {diagnostics.mode.toUpperCase()}
                </span>
                <span>
                  <strong>Candidates:</strong> {diagnostics.fused_count}{" "}
                  passages (from {diagnostics.total_eligible_chunks} eligible
                  chunks)
                </span>
                <span>
                  <strong>Index Version:</strong> v{diagnostics.index_version}
                </span>
              </div>
              <div
                style={{ display: "flex", alignItems: "center", gap: "6px" }}
              >
                <Clock size={14} />
                <span>
                  Total: <strong>{diagnostics.timings.total_ms}ms</strong>{" "}
                  (Dense: {diagnostics.timings.dense_ms}ms, Sparse:{" "}
                  {diagnostics.timings.sparse_ms}ms, Fusion:{" "}
                  {diagnostics.timings.fusion_ms}ms)
                </span>
              </div>
            </div>
          )}

          {/* Guidance Note */}
          {diagnostics && (
            <p
              style={{
                fontSize: "11px",
                color: "var(--text-tertiary, #8e8e93)",
                margin: "-8px 0 0 0",
                fontStyle: "italic",
              }}
            >
              Note: {diagnostics.score_explanation}
            </p>
          )}

          {/* Passages Results List */}
          {passages !== null && (
            <div
              style={{ display: "flex", flexDirection: "column", gap: "12px" }}
            >
              {passages.length === 0 ? (
                <div
                  style={{
                    textAlign: "center",
                    padding: "32px 0",
                    color: "var(--text-secondary)",
                  }}
                >
                  <p style={{ margin: 0, fontSize: "14px" }}>
                    No matching evidence passages found in the selected
                    paper(s).
                  </p>
                </div>
              ) : (
                passages.map((p) => (
                  <div
                    key={`${p.chunk_id}-${p.rank}`}
                    data-testid="passage-card"
                    style={{
                      padding: "16px",
                      borderRadius: "var(--r-lg)",
                      background: "var(--surface)",
                      border: "1px solid var(--hairline)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "8px",
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: "8px",
                      }}
                    >
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: "8px",
                        }}
                      >
                        <Badge variant="info">
                          #{p.rank} · Score {p.score}
                        </Badge>
                        <Badge variant="neutral">
                          {p.paper_title || "Paper"}
                        </Badge>
                        <span
                          style={{
                            fontSize: "12px",
                            color: "var(--text-secondary)",
                            fontWeight: 500,
                          }}
                        >
                          Section: {p.section} · p.{p.page_start}
                          {p.page_end > p.page_start ? `–${p.page_end}` : ""}
                        </span>
                      </div>

                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: "8px",
                        }}
                      >
                        {p.dense_rank && (
                          <span
                            style={{
                              fontSize: "11px",
                              color: "var(--text-tertiary, #8e8e93)",
                            }}
                          >
                            Dense #{p.dense_rank} ({p.dense_score})
                          </span>
                        )}
                        {p.sparse_rank && (
                          <span
                            style={{
                              fontSize: "11px",
                              color: "var(--text-tertiary, #8e8e93)",
                            }}
                          >
                            Sparse #{p.sparse_rank} ({p.sparse_score})
                          </span>
                        )}
                        <Button
                          variant="soft"
                          size="sm"
                          onClick={() => {
                            const found = readyPapers.find(
                              (item) => item.id === p.paper_id,
                            );
                            if (found) handleOpenPdfModal(found, p.page_start);
                          }}
                        >
                          <ExternalLink size={12} />
                          <span>View Page {p.page_start}</span>
                        </Button>
                      </div>
                    </div>

                    <p
                      style={{
                        fontSize: "13px",
                        lineHeight: 1.6,
                        color: "var(--text-primary)",
                        margin: 0,
                        background: "var(--surface-sunken)",
                        padding: "10px 12px",
                        borderRadius: "var(--r-md)",
                        fontFamily: "var(--font-mono, monospace)",
                      }}
                    >
                      {p.text}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </Card>
      )}

      {/* PDF Viewer Modal */}
      {modalPaper && (
        <PdfViewerModal
          isOpen={isPdfModalOpen}
          paper={modalPaper}
          initialPage={modalPage}
          onClose={() => {
            setIsPdfModalOpen(false);
            setModalPaper(null);
          }}
        />
      )}
    </div>
  );
};
