import { useState } from "react";
import { useOutletContext } from "react-router-dom";

import { NavIcon } from "../components/home/HomeIcons";
import {
  getUpdateProjectErrorMessage,
  useUpdateProject,
} from "../hooks/useDrive";

const STATUS_OPTIONS = [
  { value: "planned", label: "Planned", tone: "slate" },
  { value: "in_progress", label: "In progress", tone: "blue" },
  { value: "on_hold", label: "On hold", tone: "amber" },
  { value: "completed", label: "Completed", tone: "green" },
];

const STATUS_DOT_TONE_CLASSES = {
  slate: "bg-[#878b96] shadow-[0_0_0_3px_rgba(135,139,150,.12)]",
  blue: "bg-[#6884e8] shadow-[0_0_0_3px_rgba(104,132,232,.12)]",
  amber: "bg-[#c8934d] shadow-[0_0_0_3px_rgba(200,147,77,.12)]",
  green: "bg-[#5da578] shadow-[0_0_0_3px_rgba(93,165,120,.12)]",
};

export default function ProjectOverviewPage() {
  const { project } = useOutletContext();
  const projectId = project.id;

  const [name, setName] = useState(project.name ?? "");
  const [description, setDescription] = useState(project.description ?? "");
  const [status, setStatus] = useState(project.status ?? "planned");
  const [dueDate, setDueDate] = useState(project.due_date ?? "");
  const [detailsMessage, setDetailsMessage] = useState("");
  const [detailsError, setDetailsError] = useState("");

  const updateProjectMutation = useUpdateProject();

  const trimmedName = name.trim();
  const trimmedDescription = description.trim();
  const normalizedDueDate = dueDate || null;
  const isDetailsDirty = (
    trimmedName !== (project.name ?? "")
    || trimmedDescription !== (project.description ?? "")
    || status !== (project.status ?? "planned")
    || normalizedDueDate !== (project.due_date ?? null)
  );
  const isSavingDetails = updateProjectMutation.isPending;
  const detailsRequestError = updateProjectMutation.error
    ? getUpdateProjectErrorMessage(updateProjectMutation.error)
    : "";
  const currentStatusOption = STATUS_OPTIONS.find((option) => option.value === status) ?? STATUS_OPTIONS[0];

  async function saveProjectDetails(event) {
    event.preventDefault();
    setDetailsMessage("");

    if (!trimmedName) {
      setDetailsError("Project name is required.");
      return;
    }
    if (trimmedName.length > 255) {
      setDetailsError("Use 255 characters or fewer for the name.");
      return;
    }
    if (trimmedDescription.length > 2000) {
      setDetailsError("Use 2000 characters or fewer for the description.");
      return;
    }

    setDetailsError("");
    try {
      await updateProjectMutation.mutateAsync({
        projectId,
        name: trimmedName,
        description: trimmedDescription,
        status,
        dueDate: dueDate || null,
      });
      setDetailsMessage("Saved");
    } catch {
      // The request error is rendered below the form.
    }
  }

  return (
    <div className="project-page min-h-full text-[#dddde0] project-overview-page">
      <main className="project-page__inner my-0 mx-auto pt-[34px] pr-0 pb-[34px] pl-0 project-overview-page__inner [@media_(max-width:720px)]:pt-[24px] [@media_(max-width:720px)]:pb-[34px]">
        <form className="project-overview-grid w-full" onSubmit={saveProjectDetails} noValidate>
          <section className="project-overview-main flex min-w-0 flex-1 flex-col">
            <div className="project-overview-title-row flex items-center justify-between gap-[24px] [@media_(max-width:720px)]:items-start [@media_(max-width:720px)]:flex-col [@media_(max-width:720px)]:gap-[14px]">
              <div className="project-overview-title-block min-w-0 flex-1 [&_input]:w-full [&_input]:min-w-0 [&_input]:p-0 [&_input]:border-0 [&_input]:outline-0 [&_input]:text-[#eeeeef] [&_input]:bg-transparent [&_input]:text-[22px] [&_input]:font-[560] [&_input]:leading-[1.1] [&_input]:tracking-[-.035em] [&_input:focus]:text-[#fff] [@media_(max-width:720px)]:[&_input]:text-[20px]">
                <label htmlFor="project-overview-name" className="sr-only">Project name</label>
                <input
                  id="project-overview-name"
                  type="text"
                  value={name}
                  maxLength={255}
                  disabled={isSavingDetails}
                  aria-invalid={Boolean(detailsError)}
                  onChange={(event) => {
                    setName(event.target.value);
                    setDetailsError("");
                    setDetailsMessage("");
                  }}
                />
              </div>
              <button
                type="submit"
                className="project-overview-save inline-flex h-[28px] min-w-[56px] flex-none items-center justify-center rounded-[6px] border border-[#34363b] bg-[#1c1d21] px-[10px] text-[11px] font-[580] text-[#a7a8ac] transition-colors hover:bg-[#24262a] hover:text-[#e9e9ea] disabled:cursor-not-allowed disabled:opacity-[.52]"
                disabled={isSavingDetails || !isDetailsDirty || !trimmedName}
              >
                {isSavingDetails ? "Saving..." : "Save"}
              </button>
            </div>

            {detailsError || detailsRequestError ? (
              <p role="alert" className="project-overview-form-error mt-[20px] rounded-[7px] border border-[#5d373c] bg-[#291719] px-3 py-2 text-sm text-[#e1a1a7]">{detailsError || detailsRequestError}</p>
            ) : detailsMessage ? (
              <p className="project-overview-form-message mt-[20px] rounded-[7px] border border-[#31523d] bg-[#17251c] px-3 py-2 text-sm text-[#a9d7b8]">{detailsMessage}</p>
            ) : null}

            <div className="project-overview-properties mt-[26px] grid gap-[18px]">
              <div className="project-overview-property-row grid items-center gap-[24px] text-[13px] [@media_(max-width:720px)]:grid-cols-1 [@media_(max-width:720px)]:gap-[7px]">
                <label className="project-overview-property-label text-[#96979c] font-[620]" htmlFor="project-overview-status">Status</label>
                <div className="project-overview-property-value min-w-0">
                  <div className={`project-overview-status-pill project-overview-status-pill--${currentStatusOption.tone} relative inline-grid h-[28px] max-w-full grid-cols-[10px_minmax(0,1fr)_12px] items-center gap-[7px] rounded-full px-[11px] text-[13px] font-[580] leading-none transition-colors [&_svg]:h-[12px] [&_svg]:w-[12px] [&_svg]:text-current [&_select]:absolute [&_select]:inset-0 [&_select]:h-full [&_select]:w-full [&_select]:cursor-pointer [&_select]:appearance-none [&_select]:border-0 [&_select]:bg-transparent [&_select]:opacity-0 [&_select]:outline-0`}>
                    <i className={`status-dot h-[8px] w-[8px] rounded-full bg-[#777a82] ${STATUS_DOT_TONE_CLASSES[getStatusTone(status)] ?? ""}`} />
                    <span className="min-w-0 overflow-hidden text-ellipsis whitespace-nowrap">{currentStatusOption.label}</span>
                    <select
                      id="project-overview-status"
                      value={status}
                      disabled={isSavingDetails}
                      onChange={(event) => {
                        setStatus(event.target.value);
                        setDetailsMessage("");
                      }}
                    >
                      {STATUS_OPTIONS.map((option) => (
                        <option key={option.value} value={option.value}>{option.label}</option>
                      ))}
                    </select>
                    <NavIcon type="chevron-down" />
                  </div>
                </div>
              </div>

              <div className="project-overview-property-row grid items-center gap-[24px] text-[13px] [@media_(max-width:720px)]:grid-cols-1 [@media_(max-width:720px)]:gap-[7px]">
                <label className="project-overview-property-label text-[#96979c] font-[620]" htmlFor="project-overview-due-date">Due date</label>
                <div className="project-overview-property-value min-w-0">
                  <div className="project-overview-date project-overview-date--plain inline-grid h-[30px] min-w-[160px] items-center rounded-[5px] px-0 transition-colors [&_input]:h-full [&_input]:min-w-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-[13px] [&_input]:font-[580] [&_input]:text-[#dedee0] [&_input]:outline-0 [&_input]:scheme-dark">
                    <input
                      id="project-overview-due-date"
                      type="date"
                      value={dueDate}
                      disabled={isSavingDetails}
                      onChange={(event) => {
                        setDueDate(event.target.value);
                        setDetailsMessage("");
                      }}
                    />
                  </div>
                </div>
              </div>

            </div>

            <div className="project-overview-description-section mt-[34px] flex min-h-0 flex-1 border-t border-[#2a2b2f] pt-[34px]">
              <label className="project-overview-description flex min-h-0 flex-1 flex-col" htmlFor="project-overview-description">
                <span className="sr-only">Description</span>
                <textarea
                  id="project-overview-description"
                  className="min-h-[180px] flex-1 w-full resize-none border-0 bg-transparent px-0 py-0 text-[13px] leading-[1.6] text-[#dedee0] outline-none placeholder:text-[#62646a]"
                  value={description}
                  maxLength={2000}
                  placeholder="Add a description..."
                  disabled={isSavingDetails}
                  onChange={(event) => {
                    setDescription(event.target.value);
                    setDetailsError("");
                    setDetailsMessage("");
                  }}
                />
                <small className="mt-3 block text-right text-xs text-[#666970]">{description.length} / 2000</small>
              </label>
            </div>
          </section>
        </form>
      </main>
    </div>
  );
}

function getStatusTone(status) {
  return STATUS_OPTIONS.find((option) => option.value === status)?.tone ?? "slate";
}
