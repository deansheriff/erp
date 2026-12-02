/** The announcement shapes the API returns (ADR 0036). */

export type Announcement = {
  id: string;
  title: string;
  excerpt: string;
  poster: string;
  posted_at: string;
  audience: string;
  requires_ack: boolean;
  acknowledged: boolean;
  read: boolean;
  mine: boolean;
  attachments: number;
  acknowledged_count: number;
  recipient_count: number;
  withdrawn: boolean;
};

export type Feed = { announcements: Announcement[]; to_acknowledge: number; can_post: boolean };

export type AnnouncementDetail = Announcement & {
  body: string;
  files: { url: string; name: string; size_bytes: number }[];
};
