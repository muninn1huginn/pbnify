/**
 * PBNify's modules as the landing shows them. Every `to` is a route of the console (App.tsx): a visitor who is not
 * signed in is sent to the sign-in page first and back there after. `admin`: only admins have the page.
 */
export type ModuleShape = "floppy" | "crt" | "cd" | "folder" | "window" | "chip" | "tower" | "rocket" | "radar" | "robot";

export type Module = { id: string; name: string; exe: string; shape: ModuleShape; to: string; admin?: boolean; blurb: string; does: string[] };

export const MODULES: Module[] = [
  {
    id: "wayback", name: "Wayback Restore", exe: "WAYBACK.EXE", shape: "floppy", to: "/sites",
    blurb: "Old sites brought back from the Web Archive, page by page.",
    does: ["New site → Web Archive", "Snapshots reviewed before they go live", "Links and assets of the old site kept"],
  },
  {
    id: "aigen", name: "AI Site Generator", exe: "AIGEN.EXE", shape: "crt", to: "/sites",
    blurb: "Whole sites written by the AI Generator, from the brand to the last page.",
    does: ["New site → AI", "Pages, images and structure generated", "Released, reviewed and put live"],
  },
  {
    id: "publishing", name: "Publishing", exe: "PUBLISH.EXE", shape: "window", to: "/publishing",
    blurb: "New articles on live sites, on a schedule, made from the site's own pages.",
    does: ["Plans per site", "Approvals and a real budget", "A post counts once it is seen on the site"],
  },
  {
    id: "seo", name: "SEO & Indexing", exe: "INDEX.EXE", shape: "cd", to: "/indexing",
    blurb: "Which pages search engines know, checked on a schedule.",
    does: ["Daily runs at the hour you choose", "Keywords and headings", "DataForSEO when it is set up"],
  },
  {
    id: "links", name: "Link Placement", exe: "LINKS.EXE", shape: "folder", to: "/link-placement",
    blurb: "Links placed on the network's pages and kept track of.",
    does: ["Placements per site", "Anchors and targets", "Checked where they live"],
  },
  {
    id: "redirects", name: "Redirect Manager", exe: "REDIRECT.EXE", shape: "chip", to: "/redirects",
    blurb: "HTTP redirects served by each site's own Caddy config.",
    does: ["Exact and prefix rules, 301 to 308", "Loops and chains caught before a deploy", "Checked live, rolled back on a miss"],
  },
  {
    id: "servers", name: "Servers", exe: "SERVERS.EXE", shape: "tower", to: "/servers", admin: true,
    blurb: "The machines the sites run on, set up and watched.",
    does: ["Providers and costs", "Files on the server", "Prepared with one button"],
  },
  {
    id: "deploys", name: "Deployments", exe: "DEPLOY.EXE", shape: "rocket", to: "/jobs",
    blurb: "Every launch, release and change as a job with its log.",
    does: ["Jobs & Logs", "Steps, retries and errors", "What ran, when and by whom"],
  },
  {
    id: "monitoring", name: "Monitoring", exe: "MONITOR.EXE", shape: "radar", to: "/monitoring",
    blurb: "The sites watched from the outside: up, fast, certified.",
    does: ["Uptime and response", "Certificates and DNS", "Incidents and notifications"],
  },
  {
    id: "crawlers", name: "Crawler Access", exe: "CRAWLER.EXE", shape: "robot", to: "/crawler-access", admin: true,
    blurb: "Which bots may read the sites, as a policy per site.",
    does: ["Rules by bot and category", "Experiments with a way back", "Applied in each site's snippet"],
  },
];
