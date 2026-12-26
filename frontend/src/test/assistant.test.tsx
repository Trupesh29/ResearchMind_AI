import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ResearchAssistantPage } from "../pages/ResearchAssistantPage";
import * as client from "../api/client";

const mockWorkspace = {
  id: "ws-test-1",
  name: "Machine Learning Research",
  description: "NLP and Transformers",
  paper_count: 2,
  ready_count: 2,
  created_at: "2026-10-15T00:00:00Z",
};

const mockPaper1 = {
  id: "paper-1",
  workspace_id: "ws-test-1",
  original_filename: "attention.pdf",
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
  current_run_id: "run-1",
  published_run_id: "run-1",
};

const mockPaper2 = {
  id: "paper-2",
  workspace_id: "ws-test-1",
  original_filename: "gnn.pdf",
  title: "Graph Neural Networks in Molecular Discovery",
  authors: ["Stokes et al."],
  publication_year: 2020,
  keywords: ["gnn", "molecules"],
  metadata_source: null,
  page_count: 10,
  size_bytes: 1024000,
  status: "ready" as const,
  quality: null,
  created_at: "2026-10-15T00:00:00Z",
  current_run_id: "run-2",
  published_run_id: "run-2",
};

describe("ResearchAssistantPage Split Workspace & Grounded Chat", () => {
  const onNavigateMock = vi.fn();

  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
    localStorage.setItem("selected_workspace_id", "ws-test-1");

    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      mockWorkspace,
    ]);
    vi.spyOn(client.api, "listPapers").mockResolvedValue({
      items: [mockPaper1, mockPaper2],
      next_cursor: null,
      total_count: 2,
    });
    vi.spyOn(client.api, "getPaperFileUrl").mockImplementation(
      (id: string) => `/api/papers/${id}/file`,
    );

    vi.spyOn(client.assistantApi, "listConversations").mockResolvedValue([
      {
        id: "conv-1",
        workspace_id: "ws-test-1",
        title: "Transformer Attention Analysis",
        message_count: 2,
        created_at: "2026-10-16T10:00:00Z",
        updated_at: "2026-10-16T10:05:00Z",
      },
    ]);

    vi.spyOn(client.assistantApi, "getConversation").mockResolvedValue({
      id: "conv-1",
      workspace_id: "ws-test-1",
      title: "Transformer Attention Analysis",
      messages: [
        {
          id: "msg-1",
          conversation_id: "conv-1",
          role: "user",
          content: "What is self-attention?",
          is_abstention: false,
          citations: [],
          selected_paper_ids: ["paper-1"],
          created_at: "2026-10-16T10:00:00Z",
        },
        {
          id: "msg-2",
          conversation_id: "conv-1",
          role: "assistant",
          content:
            "Self-attention computes representations without recurrence [1].",
          is_abstention: false,
          citations: [
            {
              citation_id: "[1]",
              passage_id: "chunk-1",
              paper_id: "paper-1",
              paper_title: "Attention Is All You Need",
              page_number: 3,
              exact_quote:
                "The Transformer relies entirely on self-attention mechanisms.",
              score: 0.035,
            },
          ],
          selected_paper_ids: ["paper-1"],
          created_at: "2026-10-16T10:01:00Z",
        },
      ],
      created_at: "2026-10-16T10:00:00Z",
      updated_at: "2026-10-16T10:05:00Z",
    });
  });

  it("renders split workspace with evidence viewer and grounded chat panes", async () => {
    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        /Research Assistant/i,
      );
      expect(screen.getByText(/Grounded Research Chat/i)).toBeInTheDocument();
      expect(
        screen.getAllByText(/Attention Is All You Need/i).length,
      ).toBeGreaterThan(0);
    });
  });

  it("submits research query and displays grounded response with citation pills", async () => {
    vi.spyOn(client.assistantApi, "query").mockResolvedValue({
      conversation_id: "conv-new-1",
      message_id: "msg-new-2",
      query: "How does GNN predict antibacterial activity?",
      rewritten_query: null,
      answer: "Halicin was discovered using a deep graph neural network [1].",
      is_abstention: false,
      citations: [
        {
          citation_id: "[1]",
          passage_id: "chunk-2",
          paper_id: "paper-2",
          paper_title: "Graph Neural Networks in Molecular Discovery",
          page_number: 2,
          exact_quote:
            "Halicin was discovered using a deep graph neural network.",
          score: 0.04,
        },
      ],
      retrieved_passages: [],
      timings: { retrieval_ms: 15.2, generation_ms: 45.1, total_ms: 60.3 },
    });

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    await waitFor(() => {
      expect(
        screen.getAllByText(/Attention Is All You Need/i).length,
      ).toBeGreaterThan(0);
      expect(
        screen.getByPlaceholderText(
          /Ask a grounded question across selected papers/i,
        ),
      ).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    fireEvent.change(input, {
      target: { value: "How does GNN predict antibacterial activity?" },
    });

    const askButton = screen.getByRole("button", { name: /Ask/i });
    expect(askButton).toBeEnabled();
    fireEvent.click(askButton);

    await waitFor(() => {
      expect(
        screen.getByText(
          /Halicin was discovered using a deep graph neural network/i,
        ),
      ).toBeInTheDocument();
      expect(screen.getAllByText(/\[1\]/i).length).toBeGreaterThan(0);
    });
  });

  it("displays honest abstention banner when answer has insufficient evidence", async () => {
    vi.spyOn(client.assistantApi, "query").mockResolvedValue({
      conversation_id: "conv-abstain",
      message_id: "msg-abstain-1",
      query: "What is the capital of Mars?",
      rewritten_query: null,
      answer:
        "Based on the provided research papers, there is insufficient evidence to answer your query.",
      is_abstention: true,
      citations: [],
      retrieved_passages: [],
      timings: { retrieval_ms: 12.0, generation_ms: 20.0, total_ms: 32.0 },
    });

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    await waitFor(() => {
      expect(
        screen.getAllByText(/Attention Is All You Need/i).length,
      ).toBeGreaterThan(0);
      expect(
        screen.getByPlaceholderText(
          /Ask a grounded question across selected papers/i,
        ),
      ).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    fireEvent.change(input, {
      target: { value: "What is the capital of Mars?" },
    });

    const askButton = screen.getByRole("button", { name: /Ask/i });
    expect(askButton).toBeEnabled();
    fireEvent.click(askButton);

    await waitFor(() => {
      expect(
        screen.getByText(/Honest Abstention: Evidence is insufficient/i),
      ).toBeInTheDocument();
    });
  });

  it("loads ready papers when switching workspaces via #assistant-ws-select", async () => {
    const ws2 = {
      ...mockWorkspace,
      id: "ws-test-2",
      name: "Biology Workspace",
      ready_count: 1,
    };
    const ws2Paper = {
      ...mockPaper1,
      id: "paper-bio-1",
      workspace_id: "ws-test-2",
      title: "Bio Paper",
    };

    vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
      mockWorkspace,
      ws2,
    ]);
    vi.spyOn(client.api, "listPapers").mockImplementation(
      async (wsId: string) => ({
        items: wsId === "ws-test-2" ? [ws2Paper] : [mockPaper1, mockPaper2],
        next_cursor: null,
        total_count: wsId === "ws-test-2" ? 1 : 2,
      }),
    );
    vi.spyOn(client.assistantApi, "listConversations").mockResolvedValue([]);

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    const select = await waitFor(
      () => document.getElementById("assistant-ws-select") as HTMLSelectElement,
    );
    await waitFor(() => expect(select.options.length).toBe(2));

    fireEvent.change(select, { target: { value: "ws-test-2" } });

    await waitFor(() => {
      expect(screen.getAllByText("Bio Paper").length).toBeGreaterThan(0);
      expect(document.querySelectorAll("input[type='checkbox']").length).toBe(
        1,
      );
    });
  });

  it("displays accurate verification_mode wording for NLI, heuristic fallback, and abstention", async () => {
    const querySpy = vi.spyOn(client.assistantApi, "query");
    querySpy
      .mockResolvedValueOnce({
        conversation_id: "conv-1",
        message_id: "msg-nli",
        query: "Q1",
        answer: "Verified answer [1].",
        is_abstention: false,
        verification_mode: "nli+numeric",
        citations: [],
        retrieved_passages: [],
        timings: { retrieval_ms: 10, generation_ms: 20, total_ms: 30 },
      })
      .mockResolvedValueOnce({
        conversation_id: "conv-1",
        message_id: "msg-heur",
        query: "Q2",
        answer: "Fallback answer [1].",
        is_abstention: false,
        verification_mode: "heuristic_fallback",
        citations: [],
        retrieved_passages: [],
        timings: { retrieval_ms: 10, generation_ms: 20, total_ms: 30 },
      })
      .mockResolvedValueOnce({
        conversation_id: "conv-1",
        message_id: "msg-abs",
        query: "Q3",
        answer: "Insufficient evidence.",
        is_abstention: true,
        verification_mode: "not_applicable",
        citations: [],
        retrieved_passages: [],
        timings: { retrieval_ms: 10, generation_ms: 20, total_ms: 30 },
      });

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);
    await waitFor(
      () => {
        expect(
          screen.getAllByText(/Attention Is All You Need/i).length,
        ).toBeGreaterThan(0);
      },
      { timeout: 4000 },
    );

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    const askButton = screen.getByRole("button", { name: /Ask/i });

    fireEvent.change(input, { target: { value: "Q1" } });
    fireEvent.click(askButton);
    await waitFor(() => {
      expect(
        screen.getByText(/Claim checks: Semantic NLI \+ numeric\/polarity/i),
      ).toBeInTheDocument();
    });

    fireEvent.change(input, { target: { value: "Q2" } });
    fireEvent.click(askButton);
    await waitFor(() => {
      expect(
        screen.getByText(
          /Claim checks: Heuristic fallback \(not semantically verified\)/i,
        ),
      ).toBeInTheDocument();
    });

    fireEvent.change(input, { target: { value: "Q3" } });
    fireEvent.click(askButton);
    await waitFor(() => {
      expect(
        screen.getByText(
          /Claim checks: Not applicable \(no claim verification ran\)/i,
        ),
      ).toBeInTheDocument();
    });
  });

  it("keeps the claim-check label after the new conversation reloads", async () => {
    const answer = "Attention replaces recurrence [1].";
    vi.spyOn(client.assistantApi, "query").mockResolvedValue({
      conversation_id: "conv-new",
      message_id: "msg-a",
      query: "Q1",
      answer,
      is_abstention: false,
      verification_mode: "verbatim",
      citations: [],
      retrieved_passages: [],
      timings: { retrieval_ms: 10, generation_ms: 20, total_ms: 30 },
    });
    const saved = {
      conversation_id: "conv-new",
      is_abstention: false,
      citations: [],
      selected_paper_ids: ["paper-1"],
      created_at: "2026-10-16T10:00:00Z",
    };
    const reload = vi
      .spyOn(client.assistantApi, "getConversation")
      .mockResolvedValue({
        id: "conv-new",
        workspace_id: "ws-test-1",
        title: "Q1",
        messages: [
          {
            ...saved,
            id: "msg-q",
            role: "user",
            content: "Q1 as saved",
            verification_mode: null,
          },
          {
            ...saved,
            id: "msg-a",
            role: "assistant",
            content: answer,
            verification_mode: "verbatim",
          },
        ],
        created_at: "2026-10-16T10:00:00Z",
        updated_at: "2026-10-16T10:00:00Z",
      });

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);
    await waitFor(() =>
      expect(
        screen.getAllByText(/Attention Is All You Need/i).length,
      ).toBeGreaterThan(0),
    );
    fireEvent.change(
      screen.getByPlaceholderText(
        /Ask a grounded question across selected papers/i,
      ),
      { target: { value: "Q1" } },
    );
    fireEvent.click(screen.getByRole("button", { name: /Ask/i }));

    expect(await screen.findByText("Q1 as saved")).toBeInTheDocument();
    expect(reload).toHaveBeenCalledWith("conv-new");
    expect(
      screen.getByText(/Claim checks: Quoted word for word from the paper/i),
    ).toBeInTheDocument();
  });

  it("formats markdown-lite assistant messages safely and links inline citations to evidence", async () => {
    vi.spyOn(client.assistantApi, "query").mockResolvedValue({
      conversation_id: "conv-fmt",
      message_id: "msg-fmt",
      query: "Summarize key findings",
      rewritten_query: null,
      answer: "**Key finding:**\n- Self-attention replaces recurrence [1].",
      is_abstention: false,
      verification_mode: "nli+numeric",
      citations: [
        {
          citation_id: "[1]",
          passage_id: "chunk-1",
          paper_id: "paper-1",
          paper_title: "Attention Is All You Need",
          page_number: 3,
          exact_quote:
            "The Transformer relies entirely on self-attention mechanisms.",
          score: 0.04,
        },
      ],
      retrieved_passages: [],
      timings: { retrieval_ms: 10, generation_ms: 20, total_ms: 30 },
    });

    const { container } = render(
      <ResearchAssistantPage onNavigate={onNavigateMock} />,
    );
    await waitFor(
      () => {
        expect(
          screen.getAllByText(/Attention Is All You Need/i).length,
        ).toBeGreaterThan(0);
        expect(
          screen.getByPlaceholderText(
            /Ask a grounded question across selected papers/i,
          ),
        ).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    expect(container.querySelector(".assistant-split-grid")).not.toBeNull();

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    fireEvent.change(input, { target: { value: "Summarize key findings" } });
    fireEvent.click(screen.getByRole("button", { name: /Ask/i }));

    await waitFor(() => {
      expect(screen.getByText("Key finding:")).toBeInTheDocument();
      expect(
        screen.queryByText(/\*\*Key finding:\*\*/),
      ).not.toBeInTheDocument();
      expect(
        screen.getByText(/Supporting Citation Quote \(Page 3\)/i),
      ).toBeInTheDocument();
    });
  });

  it("distinguishes abstention closest-evidence banner and renders cross-boundary page spans", async () => {
    vi.spyOn(client.assistantApi, "query").mockResolvedValueOnce({
      conversation_id: "conv-abs-closest",
      message_id: "msg-abs-closest",
      query: "What is the capital of Mars?",
      rewritten_query: null,
      answer:
        "Based on the provided research papers, there is insufficient evidence to answer your query.",
      is_abstention: true,
      verification_mode: "not_applicable",
      citations: [
        {
          citation_id: "[1]",
          passage_id: "ch-abs-1",
          paper_id: "paper-1",
          paper_title: "Attention Is All You Need",
          page_number: 1,
          page_end: 2,
          section_title: "Results",
          exact_quote: "Multi-page closest retrieved excerpt.",
          score: 0.42,
        },
      ],
      retrieved_passages: [],
      timings: { retrieval_ms: 10.0, generation_ms: 15.0, total_ms: 25.0 },
    });

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    await waitFor(() => {
      expect(
        screen.getByPlaceholderText(
          /Ask a grounded question across selected papers/i,
        ),
      ).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    fireEvent.change(input, {
      target: { value: "What is the capital of Mars?" },
    });
    const askButton = screen.getByRole("button", { name: /Ask/i });
    await waitFor(() => {
      expect(askButton).toBeEnabled();
    });
    fireEvent.click(askButton);

    await waitFor(() => {
      expect(
        screen.getByText(
          /Closest Retrieved Evidence \(insufficient to answer\):/i,
        ),
      ).toBeInTheDocument();
      expect(
        screen.getByText(
          /Closest Retrieved Passage — Not Supporting Answer \(Pages 1–2\):/i,
        ),
      ).toBeInTheDocument();
    });
  });

  it("keeps plain publication reference [2] non-clickable while [1] and [3] open page 1 and page 2", async () => {
    const pubrefCitations = [
      {
        citation_id: "[1]",
        passage_id: "ch-col-1",
        paper_id: "paper-1",
        paper_title: "Attention Is All You Need",
        page_number: 1,
        section_title: "Methodology",
        exact_quote: "This paper describes the experimental setup.",
        score: 0.95,
      },
      {
        citation_id: "[3]",
        passage_id: "ch-col-1",
        paper_id: "paper-1",
        paper_title: "Attention Is All You Need",
        page_number: 2,
        section_title: "Methodology",
        exact_quote:
          "Sparse attention [2] reduces memory usage on long sequences.",
        score: 0.95,
      },
    ];
    const pubrefAnswer =
      "This paper describes the experimental setup. [1]\nSparse attention [2] reduces memory usage on long sequences. [3]";

    vi.spyOn(client.assistantApi, "query").mockResolvedValueOnce({
      conversation_id: "conv-pubref-collision",
      message_id: "msg-pubref-collision",
      query: "Describe experimental setup and sparse attention",
      rewritten_query: null,
      answer: pubrefAnswer,
      is_abstention: false,
      verification_mode: "heuristic_fallback",
      citations: pubrefCitations,
      retrieved_passages: [],
      timings: { retrieval_ms: 10.0, generation_ms: 15.0, total_ms: 25.0 },
    });
    vi.spyOn(client.assistantApi, "getConversation").mockImplementation(
      async (convId: string) => {
        if (convId === "conv-pubref-collision") {
          return {
            id: "conv-pubref-collision",
            workspace_id: "ws-test-1",
            title: "Describe experimental setup",
            messages: [
              {
                id: "msg-pubref-u",
                conversation_id: "conv-pubref-collision",
                role: "user",
                content: "Describe experimental setup and sparse attention",
                is_abstention: false,
                citations: [],
                selected_paper_ids: ["paper-1"],
                created_at: "2026-10-16T10:02:00Z",
              },
              {
                id: "msg-pubref-collision",
                conversation_id: "conv-pubref-collision",
                role: "assistant",
                content: pubrefAnswer,
                is_abstention: false,
                citations: pubrefCitations,
                selected_paper_ids: ["paper-1"],
                created_at: "2026-10-16T10:02:01Z",
              },
            ],
            created_at: "2026-10-16T10:02:00Z",
            updated_at: "2026-10-16T10:02:01Z",
          };
        }
        return {
          id: "conv-1",
          workspace_id: "ws-test-1",
          title: "Transformer Attention Analysis",
          messages: [],
          created_at: "2026-10-16T10:00:00Z",
          updated_at: "2026-10-16T10:05:00Z",
        };
      },
    );

    render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

    await waitFor(() => {
      expect(
        screen.getByPlaceholderText(
          /Ask a grounded question across selected papers/i,
        ),
      ).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText(
      /Ask a grounded question across selected papers/i,
    );
    fireEvent.change(input, {
      target: { value: "Describe experimental setup and sparse attention" },
    });
    const askButton = screen.getByRole("button", { name: /Ask/i });
    await waitFor(() => {
      expect(askButton).toBeEnabled();
    });
    fireEvent.click(askButton);

    await waitFor(() => {
      expect(
        screen.getByText(
          /Sparse attention \[2\] reduces memory usage on long sequences\./i,
        ),
      ).toBeInTheDocument();
    });

    // Plain publication reference [2] must remain non-clickable text (no button named [2])
    expect(screen.queryByRole("button", { name: "[2]" })).toBeNull();

    const assistantMsgs = document.querySelectorAll(
      "[data-testid='chat-message-assistant']",
    );
    const latestMsg = assistantMsgs[assistantMsgs.length - 1] as HTMLElement;
    const latestButtons = latestMsg.querySelectorAll("button");

    // [1] opens Page 1 and its quote
    const cit1 = Array.from(latestButtons).find((b) =>
      b.textContent?.trim().startsWith("[1]"),
    )!;
    fireEvent.click(cit1);
    await waitFor(() => {
      const banner = screen.getByTestId("evidence-quote-banner");
      expect(banner).toHaveTextContent(
        /Supporting Citation Quote \(Page 1\):/i,
      );
      expect(banner).toHaveTextContent(
        /"This paper describes the experimental setup\."/i,
      );
    });

    // [3] opens Page 2 and its quote
    const cit3 = Array.from(latestButtons).find((b) =>
      b.textContent?.trim().startsWith("[3]"),
    )!;
    fireEvent.click(cit3);
    await waitFor(() => {
      const banner = screen.getByTestId("evidence-quote-banner");
      expect(banner).toHaveTextContent(
        /Supporting Citation Quote \(Page 2\):/i,
      );
      expect(banner).toHaveTextContent(
        /"Sparse attention \[2\] reduces memory usage on long sequences\."/i,
      );
    });
  });

  describe("conversation persistence", () => {
    const savedKey = (wsId: string) => `researchmind_assistant_conv:${wsId}`;
    const conversation = (id: string, wsId: string) => ({
      id,
      workspace_id: wsId,
      title: `Title ${id}`,
      message_count: 2,
      created_at: "2026-10-16T10:00:00Z",
      updated_at: "2026-10-16T10:05:00Z",
    });
    const conversationSelect = async () =>
      (await screen.findByRole("option", { name: "New Conversation" })).closest(
        "select",
      ) as HTMLSelectElement;

    it("restores the saved conversation after a reload", async () => {
      sessionStorage.setItem(savedKey("ws-test-1"), "conv-1");
      render(<ResearchAssistantPage onNavigate={onNavigateMock} />);

      expect(
        await screen.findByText("What is self-attention?"),
      ).toBeInTheDocument();
      expect((await conversationSelect()).value).toBe("conv-1");
    });

    it("keeps each workspace's saved conversation when switching workspaces", async () => {
      vi.spyOn(client.api, "listAllWorkspaces").mockResolvedValue([
        mockWorkspace,
        { ...mockWorkspace, id: "ws-test-2", name: "Biology Workspace" },
      ]);
      vi.spyOn(client.assistantApi, "listConversations").mockImplementation(
        async (wsId: string) => [
          conversation(wsId === "ws-test-2" ? "conv-bio" : "conv-1", wsId),
        ],
      );
      sessionStorage.setItem(savedKey("ws-test-1"), "conv-1");
      sessionStorage.setItem(savedKey("ws-test-2"), "conv-bio");
      render(<ResearchAssistantPage onNavigate={onNavigateMock} />);
      await screen.findByText("What is self-attention?");

      fireEvent.change(
        document.getElementById("assistant-ws-select") as HTMLSelectElement,
        { target: { value: "ws-test-2" } },
      );

      await waitFor(() =>
        expect(client.assistantApi.getConversation).toHaveBeenCalledWith(
          "conv-bio",
        ),
      );
      expect(sessionStorage.getItem(savedKey("ws-test-1"))).toBe("conv-1");
      expect(sessionStorage.getItem(savedKey("ws-test-2"))).toBe("conv-bio");
    });

    it("starts New Conversation empty and does not restore the old one on reload", async () => {
      sessionStorage.setItem(savedKey("ws-test-1"), "conv-1");
      const view = render(
        <ResearchAssistantPage onNavigate={onNavigateMock} />,
      );
      await screen.findByText("What is self-attention?");

      fireEvent.change(await conversationSelect(), { target: { value: "" } });
      expect(
        screen.queryByText("What is self-attention?"),
      ).not.toBeInTheDocument();

      view.unmount();
      render(<ResearchAssistantPage onNavigate={onNavigateMock} />);
      expect((await conversationSelect()).value).toBe("");
      expect(
        screen.queryByText("What is self-attention?"),
      ).not.toBeInTheDocument();
    });

    it("does not let a late conversation list replace a question already in flight", async () => {
      sessionStorage.setItem(savedKey("ws-test-1"), "conv-1");
      let resolveList!: (value: ReturnType<typeof conversation>[]) => void;
      vi.spyOn(client.assistantApi, "listConversations").mockReturnValue(
        new Promise((resolve) => {
          resolveList = resolve;
        }),
      );
      vi.spyOn(client.assistantApi, "query").mockReturnValue(
        new Promise(() => {}),
      );
      render(<ResearchAssistantPage onNavigate={onNavigateMock} />);
      await waitFor(() =>
        expect(document.querySelectorAll("input[type='checkbox']").length).toBe(
          2,
        ),
      );

      const input = screen.getByPlaceholderText(/Ask/i);
      fireEvent.change(input, { target: { value: "How is it trained?" } });
      fireEvent.submit(input.closest("form") as HTMLFormElement);
      await waitFor(() =>
        expect(client.assistantApi.query).toHaveBeenCalledTimes(1),
      );
      resolveList([conversation("conv-1", "ws-test-1")]);

      expect((await conversationSelect()).value).toBe("");
      expect(client.assistantApi.getConversation).not.toHaveBeenCalled();
      expect(screen.getByText("How is it trained?")).toBeInTheDocument();
    });
  });
});
