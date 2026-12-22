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
  verdict?: string;
  operations_performed: string[];
  original_preview_url?: string | null;
  processed_preview_url?: string | null;
  error?: string | null;
};

export type QualityIssue = {
  code: string;
  severity: string;
  label: string;
};

export type QualityAnalysis = {
  width?: number;
  height?: number;
  color_space?: string;
  resolution?: string;
  image_kind?: string;
  mean_brightness?: number;
  paper_bg_brightness?: number;
  text_paper_separation?: number;
  contrast_std?: number;
  noise_sigma?: number;
  edge_sharpness?: number;
  skew_angle?: number;
  bg_illumination_range?: number;
  has_colored_stamps_or_markings?: boolean;
  has_stamps_or_signatures?: boolean;
  has_tables?: boolean;
  detected_elements?: string[];
  overall_condition?: string;
  issues?: QualityIssue[];
};

export type PlanOperation = {
  key?: string;
  operation: string;
  reason: string;
};

export type ProcessingPlan = {
  preset: string;
  is_noop: boolean;
  summary: string;
  selected_operations: PlanOperation[];
  avoided_operations: PlanOperation[];
  preservation_targets: string[];
  warnings?: string[];
};

export type QualityMetricsSnapshot = {
  brightness: number;
  contrast_separation: number;
  noise_sigma: number;
  edge_sharpness: number;
  clipped_white_pct: number;
};

export type QualityValidation = {
  passed: boolean;
  verdict: string;
  reason: string;
  ssim?: number;
  psnr?: number;
  metrics_before?: QualityMetricsSnapshot;
  metrics_after?: QualityMetricsSnapshot;
  failures?: string[];
};

export type AnalyzeQualityResult = {
  id: string;
  success: boolean;
  file_kind: string;
  pdf_kind?: string;
  filename: string;
  file_size: number;
  sha256: string;
  total_pages?: number;
  quality_summary: string;
  analysis: QualityAnalysis;
  plan: ProcessingPlan;
  pages?: {
    page_number: number;
    filename?: string;
    kind: string;
    overall_condition: string;
    issues: QualityIssue[];
    is_noop: boolean;
    selected_operations: string[];
  }[];
};

export type RestoreEnhanceResult = {
  id: string;
  filename: string;
  success: boolean;
  job_id?: string;
  status?: string;
  file_kind?: string;
  pdf_kind?: string;
  mode: string;
  input_file?: {
    filename: string;
    type: string;
    size_bytes: number;
    sha256: string;
  };
  output_file?: OutputFileInfo;
  original_preview_url?: string | null;
  preview_url?: string | null;
  download_url?: string | null;
  restored_path?: string;
  original_text?: string;
  enhanced_text: string;
  extracted_text: string;
  quality_assessment: string;
  analysis?: QualityAnalysis;
  plan?: ProcessingPlan;
  validation?: QualityValidation;
  improvements: string[];
  pages?: ProcessedPageResult[];
  processed_pages?: number;
  failed_pages?: number;
  total_pages?: number;
  duration_ms?: number;
  disclaimer?: string;
};

export type OutputFileInfo = {
  filename: string;
  download_url: string;
  preview_url?: string | null;
  sha256?: string;
};

export type EnhanceResult = RestoreEnhanceResult;
export type RestoreResult = RestoreEnhanceResult;

export type AuthenticityFinding = {
  category: string;
  severity: string;
  page?: number | null;
  description: string;
  details: string;
  possible_explanation?: string;
  recommendation?: string;
};

export type AuthenticityCheck = {
  name: string;
  status: string;
  inspected?: string;
  result: string;
  explanation: string;
  evidence?: string | null;
  limitation?: string;
};

export type PdfSignatureInfo = {
  field_name: string;
  signed: boolean;
  signer_name?: string;
  subfilter?: string;
  reason?: string | null;
  signing_time?: string | null;
  covers_full_document?: boolean;
  coverage_note?: string;
  certificate_status?: string;
  certificates?: {
    subject: string;
    issuer: string;
    serial_number: string;
    valid_from: string;
    valid_until: string;
    expired_now: boolean;
    self_signed: boolean;
  }[];
  note?: string;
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
  signature_verification?: {
    has_digital_signature: boolean;
    signatures: PdfSignatureInfo[];
    summary: string;
  } | null;
  ela_heatmap_url?: string | null;
  forensic_metrics?: Record<string, unknown>;
  checks?: AuthenticityCheck[];
  findings: AuthenticityFinding[];
  recommendations: string[];
  summary?: string;
  limitations?: string[];
  metadata_analysis?: Record<string, unknown>;
  structural_analysis?: Record<string, unknown>;
  report_download_url?: string | null;
  disclaimer: string;
  duration_ms?: number;
};

export type InlineDiffToken = {
  op: "equal" | "delete" | "insert";
  text: string;
};

export type CompareChange = {
  type: string;
  category: string;
  significance?: string;
  page_a?: number;
  page_b?: number;
  description: string;
  location?: string;
  original?: string;
  modified?: string;
  inline_diff?: InlineDiffToken[];
};

export type TableChange = {
  table_index: number;
  page_a?: number | null;
  page_b?: number | null;
  row: number;
  col: number;
  original: string;
  modified: string;
  type: string;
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
  table_changes?: TableChange[];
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
