// Client-safe shared types for the legal assistant.

export type Citation = {
  index: number;
  actName: string;
  section: string | null;
  year: number | null;
  sourceUrl: string | null;
  excerpt: string;
  origin: "corpus" | "indiacode" | "webscrape";
  score: number | null;
};

export type Grounding = "corpus" | "indiacode" | "webscrape" | "none";

export type ChatTurn = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  grounding: Grounding;
  createdAt: string;
};

export type ThreadSummary = {
  id: string;
  title: string;
  language: string;
  matterId: string | null;
  updatedAt: string;
};

export const DOCUMENT_TYPES = [
  {
    id: "affidavit",
    name: "Affidavit",
    blurb: "General sworn statement for courts and authorities",
    fields: [
      { name: "deponentName", label: "Your full name", required: true },
      { name: "deponentAddress", label: "Your address", required: true },
      { name: "age", label: "Age", required: false },
      { name: "court", label: "Court / authority it is for", required: false },
      { name: "purpose", label: "What are you affirming?", required: true, long: true },
    ],
  },
  {
    id: "legal-notice",
    name: "Legal notice",
    blurb: "Formal notice before initiating proceedings",
    fields: [
      { name: "senderName", label: "Your name", required: true },
      { name: "senderAddress", label: "Your address", required: true },
      { name: "recipientName", label: "Recipient name", required: true },
      { name: "recipientAddress", label: "Recipient address", required: true },
      { name: "facts", label: "What happened?", required: true, long: true },
      { name: "demand", label: "What do you want them to do?", required: true, long: true },
    ],
  },
  {
    id: "rti",
    name: "RTI application",
    blurb: "Right to Information request under the RTI Act, 2005",
    fields: [
      { name: "applicantName", label: "Your name", required: true },
      { name: "applicantAddress", label: "Your address", required: true },
      { name: "publicAuthority", label: "Public authority / department", required: true },
      { name: "information", label: "Information you are seeking", required: true, long: true },
    ],
  },
  {
    id: "bail-application",
    name: "Bail application",
    blurb: "Application for regular or anticipatory bail",
    fields: [
      { name: "applicantName", label: "Applicant name", required: true },
      { name: "court", label: "Court", required: true },
      { name: "caseNumber", label: "FIR / case number", required: false },
      { name: "policeStation", label: "Police station", required: false },
      { name: "sections", label: "Sections alleged", required: false },
      { name: "grounds", label: "Grounds for bail", required: true, long: true },
    ],
  },
  {
    id: "rent-agreement",
    name: "Rent agreement",
    blurb: "Residential lease between landlord and tenant",
    fields: [
      { name: "landlord", label: "Landlord name", required: true },
      { name: "tenant", label: "Tenant name", required: true },
      { name: "propertyAddress", label: "Property address", required: true },
      { name: "rent", label: "Monthly rent", required: true },
      { name: "deposit", label: "Security deposit", required: false },
      { name: "term", label: "Duration (e.g. 11 months)", required: true },
      { name: "specialTerms", label: "Any special conditions", required: false, long: true },
    ],
  },
  {
    id: "complaint-letter",
    name: "Complaint letter",
    blurb: "Consumer or police complaint",
    fields: [
      { name: "complainantName", label: "Your name", required: true },
      { name: "complainantAddress", label: "Your address", required: true },
      { name: "against", label: "Complaint against", required: true },
      { name: "authority", label: "Authority it is addressed to", required: true },
      { name: "facts", label: "What happened?", required: true, long: true },
      { name: "relief", label: "Relief sought", required: false, long: true },
    ],
  },
  {
    id: "power-of-attorney",
    name: "Power of attorney",
    blurb: "Authorise another person to act for you",
    fields: [
      { name: "principal", label: "Your name (principal)", required: true },
      { name: "attorney", label: "Name of attorney holder", required: true },
      { name: "powers", label: "Powers being granted", required: true, long: true },
      { name: "duration", label: "Validity period", required: false },
    ],
  },
] as const;

export type DocumentTypeId = (typeof DOCUMENT_TYPES)[number]["id"];

export function documentTypeName(id: string): string {
  return DOCUMENT_TYPES.find((type) => type.id === id)?.name ?? id;
}

// ── Document Intelligence types ──────────────────────────────────

export type ProcessedPageResult = {
  page_number: number;
  filename?: string;
  kind: string;
  status: string;
  operations_performed: string[];
  original_preview_url?: string | null;
  processed_preview_url?: string | null;
  error?: string | null;
};

export type OutputFileInfo = {
  filename: string;
  download_url: string;
  preview_url?: string | null;
  sha256?: string;
};

export type EnhanceResult = {
  id: string;
  filename: string;
  success: boolean;
  job_id?: string;
  status?: string;
  file_kind?: string;
  pdf_kind?: string;
  mode: string;
  enhanced_text: string;
  original_text: string;
  improvements: string[];
  quality_assessment?: string;
  original_preview_url?: string | null;
  preview_url?: string | null;
  download_url?: string | null;
  output_file?: OutputFileInfo;
  pages?: ProcessedPageResult[];
  processed_pages?: number;
  failed_pages?: number;
  total_pages?: number;
  duration_ms?: number;
};

export type RestoreResult = {
  id: string;
  filename: string;
  success: boolean;
  job_id?: string;
  status?: string;
  file_kind?: string;
  restored_path?: string;
  download_url?: string | null;
  preview_url?: string | null;
  original_preview_url?: string | null;
  output_file?: OutputFileInfo;
  extracted_text: string;
  quality_assessment: string;
  improvements: string[];
  pages?: ProcessedPageResult[];
  processed_pages?: number;
  failed_pages?: number;
  total_pages?: number;
  duration_ms?: number;
  disclaimer?: string;
};

export type AuthenticityFinding = {
  category: string;
  severity: string;
  description: string;
  details: string;
  recommendation?: string;
};

export type AuthenticityCheck = {
  name: string;
  status: string;
  result: string;
  explanation: string;
  evidence?: string | null;
};

export type AuthenticityDocumentInfo = {
  filename: string;
  file_type: string;
  mime_type: string;
  file_size: number;
  sha256: string;
  metadata?: Record<string, unknown>;
};

export type AuthenticityResult = {
  id: string;
  filename: string;
  success: boolean;
  job_id?: string;
  status?: string;
  verification_status?: string;
  overall_risk_level: string;
  confidence: string;
  document_info?: AuthenticityDocumentInfo;
  checks?: AuthenticityCheck[];
  findings: AuthenticityFinding[];
  recommendations: string[];
  summary?: string;
  limitations?: string[];
  metadata_analysis?: Record<string, unknown>;
  structural_analysis?: Record<string, unknown>;
  disclaimer: string;
  duration_ms?: number;
};

export type CompareChange = {
  type: string;
  category: string;
  description: string;
  location?: string;
  original?: string;
  modified?: string;
};

export type CompareResult = {
  document1: { id: string; filename: string };
  document2: { id: string; filename: string };
  success: boolean;
  job_id?: string;
  status?: string;
  identical?: boolean;
  comparison_type?: string;
  summary: string;
  similarity_score: number;
  similarity_percentage?: number;
  changes: CompareChange[];
  semantic_analysis: string;
  statistics: Record<string, unknown>;
  doc1_preview?: string;
  doc2_preview?: string;
  doc1_preview_url?: string | null;
  doc2_preview_url?: string | null;
  visual_diff_url?: string | null;
  report_download_url?: string | null;
  page_differences?: { page_number: number; status: string; similarity_score: number }[];
  duration_ms?: number;
};

export type SummarizeResult = {
  id: string;
  filename: string;
  success: boolean;
  document_type?: string;
  summary?: string;
  key_entities?: string[];
  obligations?: string[];
  dates?: string[];
  risks?: string[];
  risk_analysis?: string;
  recommendations?: string[];
};

export type DocumentQAResult = {
  id: string;
  filename: string;
  question: string;
  answer: string;
};
