export interface ItemLocation {
  campus?: string;
  zone?: string;
  place?: string;
  floor?: string;
}

export interface PublicItem {
  id: string;
  type: "lost" | "found";
  status: "open" | "returned" | "revoked" | "merged" | string;
  category?: string;
  subcategory?: string;
  color?: string;
  brand?: string;
  description?: string;
  handover_location?: string;
  event_time?: string;
  created_at?: string;
  location?: ItemLocation;
  image_path?: string;
  thumb_url?: string;
  image_url?: string;
}

export interface ItemSearchEntry {
  item: PublicItem;
  relevance?: number | null;
}

export interface ItemsListResponse {
  total: number;
  page: number;
  page_size: number;
  results: ItemSearchEntry[];
}

export interface ItemDetailResponse {
  item: PublicItem;
}

export interface ItemsSummaryResponse {
  open_found_count: number;
  returned_count: number;
  lost_count: number;
  found_count: number;
  total_service_records: number;
}

export interface AuthStatusResponse {
  access_required: boolean;
  authenticated: boolean;
  data_mode: "formal" | "test";
}

export interface BootstrapResponse {
  data_mode: "formal" | "test";
  categories: string[];
  campuses: string[];
  capabilities: {
    llm: { configured: boolean; model: string };
    embedding: { embedding_available?: boolean; method?: string; model?: string };
    clip: { available?: boolean; model?: string };
  };
}

export interface BreakdownDim {
  similarity: number | null;
  original_weight?: number;
  weighted_contribution?: number;
  reason?: string;
  spatial_distance_m?: number | null;
  spatial_status?: string;
  method?: string;
  detail?: string;
}

export interface MatchWeightConfig {
  category?: string;
  subcategory?: string;
  source?: string;
  description?: string;
  weights?: Record<string, number>;
}

export interface MatchCandidate {
  item: PublicItem;
  score: number;
  match_level?: string;
  match_level_label?: string;
  match_reasons?: string[];
  compared_dimensions?: string[];
  effective_weight?: number;
  effective_weight_percent?: number;
  information_sufficient?: boolean;
  excluded?: boolean;
  exclusion_reason?: string;
  conflicts?: {
    time?: boolean;
    category?: boolean;
    brand?: boolean;
  };
  weight_mode?: "adaptive" | "fixed" | string;
  weight_config?: MatchWeightConfig | null;
  semantic_method?: string;
  breakdown?: Record<string, BreakdownDim>;
}

export interface MatchRunResponse {
  source_item?: PublicItem;
  candidates: MatchCandidate[];
  candidate_count?: number;
  excluded_count?: number;
  excluded_by_status?: number;
  excluded_by_time_conflict?: number;
  insufficient_information_count?: number;
  weight_mode?: "adaptive" | "fixed" | string;
  weight_config?: MatchWeightConfig | null;
  weights?: Record<string, number>;
  minimum_effective_weight?: number;
  image_similarity_available?: boolean;
  semantic_embedding?: { embedding_available?: boolean; method?: string; model?: string };
  message?: string;
}
