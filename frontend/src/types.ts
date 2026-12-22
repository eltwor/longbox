export type LibrarySeries = {
  canonical_series_id: number;
  cv_volume_id: number;
  name: string;
  linked: boolean;
  issue_count: number;
  read_count: number;
  reading: boolean;
  favourite: boolean;
  tags: string[];
};

export type LibraryIssue = {
  canonical_issue_id: number;
  canonical_series_id: number | null;
  series_name: string;
  issue_number: string;
  title: string;
  cover_date: string | null;
  store_date: string | null;
  cover_url: string | null;
  read: boolean;
  read_at: string | null;
};

export type LibraryList = {
  id: number;
  name: string;
  issue_count: number;
};

export type LibraryData = {
  series: LibrarySeries[];
  issues: LibraryIssue[];
  lists: LibraryList[];
};
