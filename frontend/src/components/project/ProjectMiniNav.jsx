import { NavLink, useLocation } from "react-router-dom";

import { toPathSafeProjectId } from "../../lib/projectRouting";

const NAV_ITEMS = [
  { id: "overview", label: "Overview" },
  { id: "design", label: "Design" },
  { id: "labeling", label: "Labeling" },
  { id: "assemble", label: "Assemble" },
];

export default function ProjectMiniNav({ projectId }) {
  const routeProjectId = toPathSafeProjectId(projectId);
  const location = useLocation();
  const isDesignWorkflow = location.pathname.endsWith("/new-entry");

  return (
    <nav aria-label="Project sections" className="project-subnav mt-[20px] h-[66px] flex items-end gap-[34px] [@media_(max-width:720px)]:mt-[16px] [@media_(max-width:720px)]:gap-[22px] [@media_(max-width:720px)]:overflow-x-auto">
      {NAV_ITEMS.map(({ id, label }) => {
        const href = resolveTabHref(id, routeProjectId);

        return (
          <NavLink
            key={id}
            to={href}
            end
            className={({ isActive }) => (
              `project-subnav__link relative h-[50px] inline-flex items-center pt-[4px] pr-[2px] pb-0 pl-[2px] text-[#77797f] text-[18px] font-[540] no-underline [&::after]:absolute [&::after]:right-0 [&::after]:bottom-[-1px] [&::after]:left-0 [&::after]:h-[1px] [&::after]:bg-transparent [&:hover]:text-[#c6c6c9] [&.is-active]:text-[#f0f0f2] [&.is-active::after]:bg-[#8e91e8] [@media_(max-width:720px)]:text-[16px]${isActive || (id === "design" && isDesignWorkflow) ? " is-active" : ""}`
            )}
          >
            {label}
          </NavLink>
        );
      })}
    </nav>
  );
}

function resolveTabHref(tabId, projectId) {
  if (tabId === "design") {
    return `/project/${projectId}`;
  }
  if (tabId === "overview") {
    return `/project/${projectId}/overview`;
  }
  if (tabId === "labeling") {
    return `/project/${projectId}/labeling`;
  }
  if (tabId === "assemble") {
    return `/project/${projectId}/assemble`;
  }
  return null;
}
