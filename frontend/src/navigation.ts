import {
  BarChart3,
  Boxes,
  Activity,
  ClipboardList,
  Flag,
  HeartHandshake,
  History,
  LayoutDashboard,
  LineChart,
  MapPinned,
  PackageCheck,
  ShieldAlert,
  ShoppingCart,
  Tag,
  Truck,
  Workflow,
  type LucideIcon,
} from "lucide-react";

import type { Role } from "@/lib/api";

export interface NavItem {
  label: string;
  path: string;
  icon: LucideIcon;
  /** Planned for a later phase: shown disabled, no route yet. */
  planned?: boolean;
}

/** Role-specific navigation. Later phases add routes and drop `planned`. */
export const NAVIGATION: Record<Role, NavItem[]> = {
  MANAGER: [
    { label: "Dashboard", path: "/manager", icon: LayoutDashboard },
    { label: "Inventory", path: "/manager/inventory", icon: Boxes },
    { label: "Forecasts", path: "/manager/forecasts", icon: LineChart },
    { label: "Batch risk", path: "/manager/risk", icon: ShieldAlert },
    { label: "Markdowns", path: "/manager/markdowns", icon: Tag },
    { label: "Donations", path: "/manager/donations", icon: HeartHandshake },
    { label: "Workflow", path: "/manager/workflow", icon: Workflow },
    { label: "NGO network", path: "/manager/ngos", icon: MapPinned },
    { label: "Analytics", path: "/manager/analytics", icon: BarChart3 },
  ],
  STAFF: [
    { label: "Dashboard", path: "/staff", icon: LayoutDashboard },
    { label: "Inventory", path: "/staff/inventory", icon: Boxes },
    { label: "At-risk stock", path: "/staff/at-risk", icon: ShieldAlert },
    { label: "Review flags", path: "/staff/flags", icon: Flag },
    { label: "Activity", path: "/staff/activity", icon: Activity },
    { label: "Receive batches", path: "/staff/batches", icon: ClipboardList, planned: true },
    { label: "Sales", path: "/staff/sales", icon: ShoppingCart, planned: true },
  ],
  NGO: [
    { label: "Dashboard", path: "/ngo", icon: LayoutDashboard },
    { label: "Donation offers", path: "/ngo/offers", icon: PackageCheck },
    { label: "Pickups", path: "/ngo/pickups", icon: Truck },
    { label: "History", path: "/ngo/history", icon: History },
    { label: "Impact", path: "/ngo/impact", icon: HeartHandshake },
  ],
};

export function titleFor(role: Role, pathname: string): string {
  const items = NAVIGATION[role];
  const match = [...items].sort((a, b) => b.path.length - a.path.length).find((i) => pathname === i.path || pathname.startsWith(`${i.path}/`));
  return match?.label ?? "RESTOCKER";
}
