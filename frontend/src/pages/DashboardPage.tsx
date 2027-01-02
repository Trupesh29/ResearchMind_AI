import React, { useState, useEffect } from "react";
import {
  FileText,
  CheckCircle,
  AlertTriangle,
  Clock,
  ArrowRight,
  Database,
  Cpu,
  HardDrive,
  Bot,
  Folder,
} from "lucide-react";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Badge } from "../components/ui/Badge";
import {
  ReadyResponse,
  PublicConfigResponse,
  WorkspaceItem,
} from "../api/types";
import { api } from "../api/client";

interface DashboardPageProps {
  onNavigateToLibrary: () => void;
  readyStatus: "online" | "degraded" | "offline" | "loading";
  readyData: ReadyResponse | null;
  configData: PublicConfigResponse | null;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  onNavigateToLibrary,
  readyStatus,
  readyData,
  configData,
}) => {
  const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([]);
  const [isLoadingWorkspaces, setIsLoadingWorkspaces] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let isMounted = true;
    api
      .listAllWorkspaces()
      .then((items) => {
        if (isMounted) {
          setWorkspaces(items);
          setIsLoadingWorkspaces(false);
        }
      })
      .catch((err: any) => {
        if (!isMounted) return;
        setLoadError(err?.message || "Failed to load workspaces.");
        setIsLoadingWorkspaces(false);
      });
    return () => {
      isMounted = false;
    };
  }, []);

  const totalPapers = workspaces.reduce(
    (acc, w) => acc + (w.paper_count || 0),
    0,
  );
  const readyPapers = workspaces.reduce(
    (acc, w) => acc + (w.ready_count || 0),
    0,
  );
  const failedPapers = workspaces.reduce(
    (acc, w) => acc + (w.failed_count || 0),
    0,
  );
  // Neither ready nor failed: still being read and indexed.
  const processingPapers = Math.max(0, totalPapers - readyPapers - failedPapers);
  const workspacesWithPapers = workspaces.filter(
    (w) => (w.paper_count || 0) > 0,
  ).length;
  const isOnline = readyStatus === "online";
  const offlineLabel = readyStatus === "loading" ? "Checking..." : "Unavailable";

  const showCount = (count: number) =>
    isLoadingWorkspaces ? "..." : loadError ? "—" : count;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "32px" }}>
      {/* Header Row */}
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
          <h1 style={{ fontSize: "28px", marginBottom: "6px" }}>
            Workspace Dashboard
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "14px" }}>
            Overview of uploaded research documents, processing statuses, and
            system foundation.
          </p>
        </div>

        <Button variant="ink" onClick={onNavigateToLibrary}>
          <span>Open Library</span>
          <ArrowRight size={16} />
        </Button>
      </div>

      {loadError && (
        <div
          role="status"
          style={{ color: "var(--red-text)", fontSize: "13px" }}
        >
          Workspace counts are unavailable: {loadError}
        </div>
      )}

      {/* Metric KPI Cards */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
          gap: "16px",
        }}
      >
        <Card elevation={1}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "12px",
            }}
          >
            <span
              style={{
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-muted)",
              }}
            >
              Total Papers
            </span>
            <FileText size={18} color="var(--blue-action)" />
          </div>
          <div
            className="tabular-nums"
            style={{
              fontSize: "32px",
              fontWeight: 800,
              color: "var(--text-primary)",
            }}
          >
            {showCount(totalPapers)}
          </div>
          <div
            style={{
              fontSize: "12px",
              color: "var(--text-muted)",
              marginTop: "4px",
            }}
          >
            {loadError
              ? "Count unavailable"
              : workspaces.length === 0
                ? "No workspaces yet"
                : `In ${workspacesWithPapers} of ${workspaces.length} workspace${workspaces.length === 1 ? "" : "s"}`}
          </div>
        </Card>

        <Card elevation={1}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "12px",
            }}
          >
            <span
              style={{
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-muted)",
              }}
            >
              Research Workspaces
            </span>
            <Folder size={18} color="var(--blue-action)" />
          </div>
          <div
            className="tabular-nums"
            style={{
              fontSize: "32px",
              fontWeight: 800,
              color: "var(--text-primary)",
            }}
          >
            {showCount(workspaces.length)}
          </div>
          <div
            style={{
              fontSize: "12px",
              color: "var(--text-muted)",
              marginTop: "4px",
            }}
          >
            Active isolated environments
          </div>
        </Card>

        <Card elevation={1}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "12px",
            }}
          >
            <span
              style={{
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-muted)",
              }}
            >
              Ready for Search
            </span>
            <CheckCircle size={18} color="var(--green-strong)" />
          </div>
          <div
            className="tabular-nums"
            style={{
              fontSize: "32px",
              fontWeight: 800,
              color: "var(--text-primary)",
            }}
          >
            {showCount(readyPapers)}
          </div>
          <div
            style={{
              fontSize: "12px",
              color: "var(--text-muted)",
              marginTop: "4px",
            }}
          >
            Indexed in FAISS & BM25
          </div>
        </Card>

        <Card elevation={1} role="group" aria-label="Still processing">
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "12px",
            }}
          >
            <span
              style={{
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-muted)",
              }}
            >
              Still processing
            </span>
            <Clock size={18} color="var(--orange-strong)" />
          </div>
          <div
            className="tabular-nums"
            style={{
              fontSize: "32px",
              fontWeight: 800,
              color: "var(--text-primary)",
            }}
          >
            {showCount(processingPapers)}
          </div>
          <div
            style={{
              fontSize: "12px",
              color: "var(--text-muted)",
              marginTop: "4px",
            }}
          >
            Being read and indexed now
          </div>
        </Card>

        <Card elevation={1} role="group" aria-label="Failed to process">
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "12px",
            }}
          >
            <span
              style={{
                fontSize: "13px",
                fontWeight: 600,
                color: "var(--text-muted)",
              }}
            >
              Failed to process
            </span>
            <AlertTriangle size={18} color="var(--gray-500)" />
          </div>
          <div
            className="tabular-nums"
            style={{
              fontSize: "32px",
              fontWeight: 800,
              color: failedPapers > 0 ? "var(--red-strong)" : "var(--text-primary)",
            }}
          >
            {showCount(failedPapers)}
          </div>
          <div
            style={{
              fontSize: "12px",
              color: "var(--text-muted)",
              marginTop: "4px",
            }}
          >
            Open the Quality Center to see why
          </div>
        </Card>
      </div>

      {/* System Foundation & Environment Verification Panel */}
      <Card elevation={2}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: "20px",
          }}
        >
          <div>
            <h2 style={{ fontSize: "18px", marginBottom: "4px" }}>
              System Architecture & Environment
            </h2>
            <p style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
              Live runtime status verified via FastAPI <code>/api/ready</code>{" "}
              probe.
            </p>
          </div>
          <Badge
            variant={
              readyStatus === "online"
                ? "success"
                : readyStatus === "loading"
                  ? "info"
                  : "error"
            }
          >
            {readyStatus === "online"
              ? "System Operational"
              : readyStatus === "loading"
                ? "Probing..."
                : "Offline / Degraded"}
          </Badge>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            gap: "16px",
          }}
        >
          {/* Database Block */}
          <div
            style={{
              padding: "16px",
              borderRadius: "var(--r-lg)",
              background: "var(--surface-sunken)",
              boxShadow: "var(--inset-1)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                marginBottom: "8px",
              }}
            >
              <Database size={16} color="var(--blue-action)" />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  color: "var(--text-primary)",
                }}
              >
                Database
              </span>
            </div>
            <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
              <div>
                <strong>Engine:</strong> SQLite (WAL + FK)
              </div>
              <div>
                <strong>Status:</strong>{" "}
                {readyData?.checks.database?.status === "healthy"
                  ? "Operational & Schema Verified"
                  : readyData?.checks.database?.message || "Connecting..."}
              </div>
              <div>
                <strong>Schema:</strong> Alembic Head (Core & Constraints)
              </div>
            </div>
          </div>

          {/* Storage Block */}
          <div
            style={{
              padding: "16px",
              borderRadius: "var(--r-lg)",
              background: "var(--surface-sunken)",
              boxShadow: "var(--inset-1)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                marginBottom: "8px",
              }}
            >
              <HardDrive size={16} color="var(--green-strong)" />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  color: "var(--text-primary)",
                }}
              >
                Private Storage
              </span>
            </div>
            <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
              <div>
                <strong>Directory:</strong> <code>data/</code>
              </div>
              <div>
                <strong>Write Status:</strong>{" "}
                {readyData?.checks.storage?.status === "healthy"
                  ? "Writable (Verified)"
                  : readyData?.checks.storage?.message || "Checking..."}
              </div>
              <div>
                <strong>Max Upload:</strong> {configData?.max_upload_mb || 25}{" "}
                MB
              </div>
            </div>
          </div>

          {/* Machine Learning Block */}
          <div
            style={{
              padding: "16px",
              borderRadius: "var(--r-lg)",
              background: "var(--surface-sunken)",
              boxShadow: "var(--inset-1)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                marginBottom: "8px",
              }}
            >
              <Cpu size={16} color="var(--orange-strong)" />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  color: "var(--text-primary)",
                }}
              >
                ML Embedder
              </span>
            </div>
            <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
              <div>
                <strong>Model:</strong>{" "}
                {configData?.embedding_model || "all-MiniLM-L6-v2"}
              </div>
              <div>
                <strong>Dimension:</strong> 384 vectors
              </div>
              <div>
                <strong>Runtime:</strong> Installed (Weights load on demand)
              </div>
            </div>
          </div>

          {/* Generator Provider Block */}
          <div
            style={{
              padding: "16px",
              borderRadius: "var(--r-lg)",
              background: "var(--surface-sunken)",
              boxShadow: "var(--inset-1)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                marginBottom: "8px",
              }}
            >
              <Bot size={16} color="var(--ink)" />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  color: "var(--text-primary)",
                }}
              >
                Generator
              </span>
            </div>
            <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
              <div>
                <strong>Provider:</strong>{" "}
                {readyData?.checks.generator?.provider ||
                  configData?.generator_provider ||
                  "mock"}
              </div>
              <div>
                <strong>Model:</strong>{" "}
                {(readyData?.checks.generator?.provider ||
                  configData?.generator_provider ||
                  "mock") === "mock"
                  ? "None (answers quote your papers)"
                  : readyData?.checks.generator?.model || "Not reported"}
              </div>
              <div>
                <strong>Status:</strong>{" "}
                {readyData?.checks.generator?.message || "Unverified"}
              </div>
            </div>
          </div>
        </div>
      </Card>

      {/* Workspace Readiness Overview Card */}
      <Card elevation={1}>
        <h2 style={{ fontSize: "18px", marginBottom: "16px" }}>
          Workspace Foundation & Capabilities
        </h2>
        <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              padding: "12px 16px",
              borderRadius: "var(--r-md)",
              background: "var(--surface-soft)",
            }}
          >
            <div>
              <strong
                style={{ fontSize: "14px", color: "var(--text-primary)" }}
              >
                Universal Document Architecture
              </strong>
              <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                Evidence-first universal PDF research analyzer. Full local
                privacy and schema-enforced workspace isolation.
              </div>
            </div>
            <Badge variant={isOnline ? "success" : "neutral"}>
              {isOnline ? "Foundation Ready" : offlineLabel}
            </Badge>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              padding: "12px 16px",
              borderRadius: "var(--r-md)",
              background: "var(--surface)",
            }}
          >
            <div>
              <strong
                style={{ fontSize: "14px", color: "var(--text-primary)" }}
              >
                Document Library & Ingestion
              </strong>
              <div style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                Multi-file drag-and-drop, PDF validation, SHA-256 deduplication,
                PDF viewer, and Quality Center are currently active.
              </div>
            </div>
            <Badge variant={isOnline ? "success" : "neutral"}>
              {isOnline ? "Active" : offlineLabel}
            </Badge>
          </div>
        </div>
      </Card>
    </div>
  );
};
