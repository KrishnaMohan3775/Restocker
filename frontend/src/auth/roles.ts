import type { Role } from "@/lib/api";

/** URL slug <-> backend role. The backend role (from the token) always decides access. */
export const ROLE_SLUGS = { manager: "MANAGER", staff: "STAFF", ngo: "NGO" } as const satisfies Record<string, Role>;
export type RoleSlug = keyof typeof ROLE_SLUGS;

export const ROLE_HOME: Record<Role, string> = { MANAGER: "/manager", STAFF: "/staff", NGO: "/ngo" };

export const ROLE_LABEL: Record<Role, string> = { MANAGER: "Manager", STAFF: "Staff", NGO: "NGO" };

export function roleFromSlug(slug: string | undefined): Role | null {
  return slug && slug in ROLE_SLUGS ? ROLE_SLUGS[slug as RoleSlug] : null;
}

export function slugFromRole(role: Role): RoleSlug {
  return (Object.keys(ROLE_SLUGS) as RoleSlug[]).find((s) => ROLE_SLUGS[s] === role)!;
}

/** The home route of a role, used after login and when a role hits another role's page. */
export function homeFor(role: Role): string {
  return ROLE_HOME[role];
}

/** A post-login redirect target is honoured only if it belongs to the user's own role area. */
export function isAllowedPath(role: Role, path: string | undefined): path is string {
  if (!path) return false;
  const home = ROLE_HOME[role];
  return path === home || path.startsWith(`${home}/`);
}
