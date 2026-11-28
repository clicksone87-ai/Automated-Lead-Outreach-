import {
  Ban,
  BarChart3,
  CheckCircle2,
  FileSearch,
  Inbox,
  MessagesSquare,
  MailCheck,
  Palette,
  LayoutDashboard,
  ListX,
  MapPinned,
  Radar,
  Send,
  Settings2,
  Trash2,
  Users,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  shortcut?: string;
  description: string;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV: NavGroup[] = [
  {
    label: "Work",
    items: [
      { href: "/", label: "Overview", icon: LayoutDashboard, shortcut: "G O",
        description: "See today's pipeline, running agents and spend at a glance" },
      { href: "/leads", label: "Leads", icon: Users, shortcut: "G L",
        description: "Every open lead with its full history" },
      { href: "/approvals", label: "Approval queue", icon: MailCheck, shortcut: "G Q",
        description: "Approve or edit drafted emails before they reach Gmail" },
      { href: "/gmail-outbox", label: "Ready in Gmail", icon: Send, shortcut: "G E",
        description: "Emails waiting in your Gmail Drafts: send, then mark as sent" },
      { href: "/manual-outreach", label: "Manual outreach", icon: MessagesSquare, shortcut: "G M",
        description: "Find a contact, copy the ready message, send it by hand" },
      { href: "/business-search", label: "Business search", icon: MapPinned, shortcut: "G B",
        description: "Find businesses with no website or an outdated one" },
    ],
  },
  {
    label: "Results",
    items: [
      { href: "/completed", label: "Completed", icon: CheckCircle2, shortcut: "G C",
        description: "Leads you reached, with what was sent and when" },
      { href: "/inbox", label: "Inbox", icon: Inbox, shortcut: "G I",
        description: "Positive replies, deals and pricing" },
      { href: "/reports", label: "Weekly report", icon: BarChart3, shortcut: "G R",
        description: "Which sources and messages bring replies" },
    ],
  },
  {
    label: "Deliverables",
    items: [
      { href: "/audits", label: "Audits", icon: FileSearch, shortcut: "G A",
        description: "Website and SEO audit reports with evidence" },
      { href: "/previews", label: "Previews & logos", icon: Palette, shortcut: "G P",
        description: "Logo concepts and website previews, quality-checked" },
    ],
  },
  {
    label: "Set aside",
    items: [
      { href: "/not-useful", label: "Not useful", icon: ListX, shortcut: "G N",
        description: "Leads that will never be worked, with the reason" },
      { href: "/trash", label: "Trash", icon: Trash2, shortcut: "G T",
        description: "Deleted leads: restore within 15 days" },
      { href: "/suppressions", label: "Do not contact", icon: Ban, shortcut: "G X",
        description: "People and domains that are never contacted again" },
    ],
  },
  {
    label: "Configure",
    items: [
      { href: "/sources", label: "Sources", icon: Radar, shortcut: "G S",
        description: "Where leads come from, and each provider's usage" },
      { href: "/settings", label: "Settings", icon: Settings2, shortcut: "G ,",
        description: "Sender, limits, languages and pricing" },
    ],
  },
];

export const ALL_NAV_ITEMS = NAV.flatMap((g) => g.items);
