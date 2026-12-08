/** Shared API types (mirrors the backend Pydantic schemas). */

export interface Genre {
  id: number;
  slug: string;
  name_uz: string;
  name_ru: string;
}

export interface MovieCard {
  id: number;
  slug: string;
  title: string;
  title_ru?: string | null;
  poster_path?: string | null;
  backdrop_path?: string | null;
  release_year?: number | null;
  access_level: "free" | "basic" | "pro";
  is_premium?: boolean;
  imdb_rating?: number | null;
  average_rating?: number;
  views_count?: number;
  duration_seconds?: number | null;
  genres?: Genre[];
  locked?: boolean;
}

export interface VideoFileOut {
  id: number;
  quality: string;
  height?: number | null;
  status: string;
  duration_seconds?: number | null;
  size_bytes?: number | null;
}

export interface SubtitleOut {
  id: number;
  language: string;
  label: string;
  is_default?: boolean;
  url?: string | null;
}

export interface MovieDetail extends MovieCard {
  description?: string | null;
  description_ru?: string | null;
  original_title?: string | null;
  trailer_url?: string | null;
  country?: string | null;
  language?: string | null;
  age_rating?: string | null;
  cast?: { id: number; full_name: string; role?: string | null; character_name?: string | null }[];
  video_files?: VideoFileOut[];
  subtitles?: SubtitleOut[];
  is_favorite?: boolean;
  my_rating?: number | null;
  watch_progress?: number | null;
  access_denied_reason?: string | null;
}

export interface EpisodeOut {
  id: number;
  episode_number: number;
  title?: string | null;
  title_ru?: string | null;
  description?: string | null;
  poster_path?: string | null;
  duration_seconds?: number | null;
  air_date?: string | null;
  video_files?: VideoFileOut[];
  watch_progress?: number | null;
}

export interface SeasonOut {
  id: number;
  season_number: number;
  title?: string | null;
  description?: string | null;
  poster_path?: string | null;
  episodes: EpisodeOut[];
}

export interface SeriesCard {
  id: number;
  slug: string;
  title: string;
  title_ru?: string | null;
  poster_path?: string | null;
  backdrop_path?: string | null;
  release_year?: number | null;
  access_level: "free" | "basic" | "pro";
  seasons_count?: number;
  episodes_count?: number;
  views_count?: number;
  genres?: Genre[];
  locked?: boolean;
}

export interface SeriesDetail extends SeriesCard {
  description?: string | null;
  description_ru?: string | null;
  trailer_url?: string | null;
  country?: string | null;
  age_rating?: string | null;
  imdb_rating?: number | null;
  seasons: SeasonOut[];
  cast?: { id: number; full_name: string; role?: string | null }[];
  is_favorite?: boolean;
  access_denied_reason?: string | null;
}

export interface HomeSection {
  key: string;
  title: string;
  items: MovieCard[];
}

export interface ContinueItem {
  kind: "movie" | "episode";
  movie_id: number | null;
  series_id?: number | null;
  episode_id: number | null;
  title: string;
  poster_path?: string | null;
  position_seconds: number;
  duration_seconds?: number | null;
  progress: number;
}

export interface HomeResponse {
  hero: MovieCard[];
  featured_series: SeriesCard[];
  sections: HomeSection[];
  continue_watching: ContinueItem[];
  genres: Genre[];
}

export interface SubscriptionInfo {
  plan: "free" | "basic" | "pro";
  plan_name_uz: string;
  plan_name_ru: string;
  is_active: boolean;
  max_devices: number;
  max_quality: string;
  allowed_qualities: string[];
  allowed_access_levels: string[];
  has_ads: boolean;
  ad_min_seconds: number;
  ad_max_seconds: number;
  requires_channel_subscription: boolean;
  starts_at?: string | null;
  expires_at?: string | null;
  days_left?: number | null;
  duration_days?: number | null;
}

export interface UserOut {
  id: number;
  email?: string | null;
  full_name?: string | null;
  phone?: string | null;
  language: string;
  telegram_id?: number | null;
  telegram_username?: string | null;
  balance: number;
  bonus_balance: number;
  referral_code?: string | null;
  is_banned: boolean;
  created_at?: string | null;
}

export interface DeviceSession {
  id: number;
  device_name: string;
  device_type: string;
  platform?: string | null;
  ip_address?: string | null;
  last_activity_at?: string | null;
  created_at?: string | null;
  is_active: boolean;
  is_current?: boolean;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  session_id?: number | null;
}

export interface AuthResponse {
  tokens: TokenPair;
  user: UserOut;
  subscription: SubscriptionInfo;
}

export interface ProfileResponse {
  user: UserOut;
  subscription: SubscriptionInfo;
  devices: { active: number; limit: number; sessions: DeviceSession[] };
  referral_link: string;
  referral_count: number;
  referral_earned: number;
  telegram_linked: boolean;
}

export interface PlanPriceItem {
  duration_days: number;
  price: number;
}

export interface Plan {
  id: number;
  code: "free" | "basic" | "pro";
  name_uz: string;
  name_ru: string;
  description_uz?: string | null;
  description_ru?: string | null;
  price_per_day: number;
  max_devices: number;
  max_quality: string;
  min_duration_days: number;
  has_ads: boolean;
  ad_min_seconds: number;
  ad_max_seconds: number;
  allowed_access_levels: string[];
  allowed_qualities: string[];
  is_active: boolean;
  prices: PlanPriceItem[];
}

export interface SubscriptionOut {
  id: number;
  plan_code: string;
  plan_name?: string | null;
  status: string;
  starts_at: string;
  expires_at?: string | null;
  duration_days: number;
  price_paid: number;
  auto_renew: boolean;
}

export interface StreamAd {
  id: number;
  title: string;
  type: string;
  media_url?: string | null;
  text?: string | null;
  destination_url?: string | null;
  button_label?: string | null;
  duration_seconds: number;
}

export interface StreamToken {
  token: string;
  expires_in: number;
  hls_url?: string | null;
  subtitles: SubtitleOut[];
  qualities: string[];
  ad?: StreamAd | null;
}



export interface TransactionOut {
  id: number;
  reference: string;
  type: string;
  status: string;
  amount: number;
  balance_after: number;
  currency: string;
  provider?: string | null;
  description?: string | null;
  created_at: string;
}

export interface WalletOut {
  balance: number;
  bonus_balance: number;
  currency: string;
  min_topup: number;
  max_topup: number;
}

export interface ManualCard {
  id: number;
  card_number: string;
  card_holder: string;
  bank_name?: string | null;
  phone?: string | null;
}

export interface PaymentInitResponse {
  ok: boolean;
  provider: string;
  payment_url?: string | null;
  reference?: string | null;
  message: string;
  requires_receipt: boolean;
  card?: ManualCard | null;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface PublicMeta {
  app_name: string;
  env: string;
  telegram_only: boolean;
  bot_username: string;
  webapp_url: string;
  support_telegram?: string | null;
  languages: string[];
  default_language: string;
}

export interface NotificationItem {
  id: number;
  title: string;
  body: string;
  kind: string;
  is_read: boolean;
  created_at?: string | null;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  details?: Record<string, unknown> | null;
}

