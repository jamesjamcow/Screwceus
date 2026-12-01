import { Suspense, useMemo, useRef, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { Canvas } from "@react-three/fiber";
import { Center, OrbitControls, Sphere, useGLTF } from "@react-three/drei";

import ProjectPartsTable from "../components/project/ProjectPartsTable";
import {
  getDriveErrorMessage,
  useProjectParts,
  useUpdateProjectPart,
  useUploadProjectModel,
} from "../hooks/useDrive";
import { resolveApiAssetUrl } from "../lib/axios";

const EMPTY_ITEMS = [];

export default function ProjectLabelingPage() {
  const { project } = useOutletContext();
  const projectId = project.id;
  const uploadInputRef = useRef(null);
  const modelUploadMutation = useUploadProjectModel(projectId);
  const uploadedProject = modelUploadMutation.data ?? project;
  const modelUrl = resolveApiAssetUrl(uploadedProject.model_url);
  const modelClickRef = useRef(false);

  const [selectedLinkId, setSelectedLinkId] = useState(null);

  const projectPartsQuery = useProjectParts(projectId);
  const updateProjectPartMutation = useUpdateProjectPart(projectId);

  const projectPartLinks = projectPartsQuery.data ?? EMPTY_ITEMS;
  const labels = useMemo(
    () => projectPartLinks.map((link) => ({
      ...link,
      part: link.part ?? createMissingPart(link.part_id),
      point: normalizePoint(link.point),
    })),
    [projectPartLinks],
  );
  const markers = useMemo(() => {
    const markersByName = new Map();
    for (const label of labels) {
      if (!label.point) continue;
      const markerKey = label.part_name_id ?? label.id;
      if (!markersByName.has(markerKey)) {
        markersByName.set(markerKey, label);
      }
    }
    return [...markersByName.values()];
  }, [labels]);
  const activeLinkId = labels.some((label) => label.id === selectedLinkId) ? selectedLinkId : null;
  const selectedLabel = labels.find((label) => label.id === activeLinkId) ?? null;

  const labelQueryError = projectPartsQuery.error
    ? getDriveErrorMessage(projectPartsQuery.error)
    : "";
  const labelMutationError = updateProjectPartMutation.error
      ? getDriveErrorMessage(updateProjectPartMutation.error)
      : "";
  const modelUploadError = modelUploadMutation.error
    ? getDriveErrorMessage(modelUploadMutation.error)
    : "";

  const handleClearSelection = () => {
    setSelectedLinkId(null);
  };

  const handlePickModel = () => {
    uploadInputRef.current?.click();
  };

  const handleModelSelected = async (event) => {
    const selectedFile = event.target.files?.[0];
    event.target.value = "";
    if (!selectedFile) return;

    try {
      await modelUploadMutation.mutateAsync(selectedFile);
    } catch {
      // The request error is rendered below the placement map.
    }
  };

  const handleModelClick = (event) => {
    if (activeLinkId === null) {
      return;
    }

    modelClickRef.current = true;
    event.stopPropagation();

    const clickedPoint = [
      Number(event.point.x.toFixed(3)),
      Number(event.point.y.toFixed(3)),
      Number(event.point.z.toFixed(3)),
    ];

    updateProjectPartMutation.mutate({
      linkId: activeLinkId,
      point: clickedPoint,
    });
  };

  return (
    <div className="project-page min-h-full text-[#dddde0] project-labeling-page">
      <main
        className="project-page__inner my-0 mx-auto pt-[36px] pr-0 pb-[64px] pl-0 [@media_(max-width:720px)]:pt-[26px] [@media_(max-width:720px)]:pr-0 [@media_(max-width:720px)]:pb-[44px] [@media_(max-width:720px)]:pl-0 project-labeling-page__inner project-overview-page__inner [@media_(max-width:720px)]:pt-[26px] [@media_(max-width:720px)]:pr-0 [@media_(max-width:720px)]:pb-[44px] [@media_(max-width:720px)]:pl-0"
        onClick={(event) => {
          if (modelClickRef.current) {
            modelClickRef.current = false;
            return;
          }

          if (event.target.closest(".project-parts-db, .project-model-upload-control")) {
            return;
          }

          handleClearSelection();
        }}
      >
        <section className="project-overview-main min-w-0 [&_.project-overview-model__frame]:w-full [&_.project-overview-model__frame]:m-0">
          <section className="project-overview-model pt-[4px] pr-0 pb-[2px] pl-0" aria-label="Project model labels">
            <div className="project-page__section-heading flex items-end justify-between gap-[40px] mb-[24px] [&>div>span]:block [&>div>span]:mb-[7px] [&>div>span]:text-[#64666c] [&>div>span]:text-[10px] [&>div>span]:font-[680] [&>div>span]:tracking-[.1em] [&>div>span]:uppercase [&_h1]:m-0 [&_h1]:text-[#eeeeef] [&_h1]:text-[22px] [&_h1]:font-[560] [&_h1]:tracking-[-.035em] [&_h1]:leading-[1.05] [&_h2]:m-0 [&_h2]:text-[#eeeeef] [&_h2]:text-[22px] [&_h2]:font-[560] [&_h2]:tracking-[-.035em] [&_h2]:leading-[1.05] [&_h2]:text-[17px] [&>p]:max-w-[430px] [&>p]:m-0 [&>p]:text-[#77797e] [&>p]:text-[12px] [&>p]:leading-[1.55] [&>p]:text-right [@media_(max-width:720px)]:items-start [@media_(max-width:720px)]:flex-col [@media_(max-width:720px)]:gap-[10px] [@media_(max-width:720px)]:[&>p]:text-left project-page__section-heading--compact items-center mb-[14px]">
              <div><span>Model labels</span><h1>Placement map</h1></div>
              <div className="project-model-upload-control">
                <button
                  type="button"
                  className="project-page__button min-h-[32px] py-0 px-[13px] border border-[#6c72cf] rounded-[6px] text-[#fff] bg-[#5964c7] text-[12px] cursor-pointer [&:hover]:border-[#7e84dc] [&:hover]:bg-[#6570d2] [&:disabled]:opacity-[.65] [&:disabled]:cursor-wait"
                  disabled={modelUploadMutation.isPending}
                  onClick={handlePickModel}
                >
                  {modelUploadMutation.isPending ? "Uploading..." : modelUrl ? "Upload Completed" : "Upload Model"}
                </button>
                <input
                  ref={uploadInputRef}
                  type="file"
                  accept=".glb,.gltf,.gib,model/gltf-binary,model/gltf+json"
                  className="hidden"
                  onChange={handleModelSelected}
                />
              </div>
            </div>

            <div className="project-overview-model__frame my-0 mx-auto p-0 border-0 rounded-none bg-transparent">
              <div className="project-overview-model__viewport h-[430px] overflow-hidden border-0 rounded-none bg-transparent [@media_(max-width:720px)]:h-[300px]">
                {modelUrl ? (
                  <Canvas camera={{ position: [2.6, 1.6, 2.5], fov: 45 }} onPointerMissed={handleClearSelection}>
                    <ambientLight intensity={0.7} />
                    <directionalLight position={[3, 3, 2]} intensity={1.2} />
                    <directionalLight position={[-3, 2, -1]} intensity={0.65} />
                    <Suspense fallback={null}>
                      <UploadedProjectModel url={modelUrl} onClick={handleModelClick} />
                    </Suspense>
                    {markers.map((label) => (
                      <Sphere
                        key={label.id}
                        args={[0.08, 18, 18]}
                        position={label.point}
                        onClick={(event) => {
                          modelClickRef.current = true;
                          event.stopPropagation();
                          setSelectedLinkId(label.id);
                        }}
                      >
                        <meshStandardMaterial color={activeLinkId === label.id ? "#7d86ff" : "#d95c5c"} />
                      </Sphere>
                    ))}
                    <OrbitControls enablePan={false} enableDamping dampingFactor={0.08} minDistance={1.7} maxDistance={5.2} />
                  </Canvas>
                ) : (
                  <div className="project-overview-model__empty h-full flex items-center justify-center p-[20px] text-[#707278] text-[12px] text-center">
                    Upload a GLB, GLTF, or GIB file when creating the project to view it here.
                  </div>
                )}
              </div>
              <p className="project-overview-model__hint mt-[9px] mr-[3px] mb-[2px] ml-[3px] text-[#717278] text-[11px]">
                {!modelUrl
                  ? "No project model is attached yet."
                  : selectedLabel
                    ? `${selectedLabel.part_name?.name ?? selectedLabel.part.name}: ${updateProjectPartMutation.isPending ? "saving point..." : "click the model to set its point."}`
                    : "Select a label below, then click the model to set its point."}
              </p>
              {modelUploadError ? (
                <p role="alert" className="project-page__error mt-[8px] mr-[3px] mb-0 ml-[3px] text-[#df8f96] text-[12px]">
                  {modelUploadError}
                </p>
              ) : null}
            </div>
          </section>

          <section className="project-overview-parts pt-[30px]" aria-label="Project labels">
            <div className="project-page__section-heading flex items-end justify-between gap-[40px] mb-[24px] [&>div>span]:block [&>div>span]:mb-[7px] [&>div>span]:text-[#64666c] [&>div>span]:text-[10px] [&>div>span]:font-[680] [&>div>span]:tracking-[.1em] [&>div>span]:uppercase [&_h1]:m-0 [&_h1]:text-[#eeeeef] [&_h1]:text-[22px] [&_h1]:font-[560] [&_h1]:tracking-[-.035em] [&_h1]:leading-[1.05] [&_h2]:m-0 [&_h2]:text-[#eeeeef] [&_h2]:text-[22px] [&_h2]:font-[560] [&_h2]:tracking-[-.035em] [&_h2]:leading-[1.05] [&_h2]:text-[17px] [&>p]:max-w-[430px] [&>p]:m-0 [&>p]:text-[#77797e] [&>p]:text-[12px] [&>p]:leading-[1.55] [&>p]:text-right [@media_(max-width:720px)]:items-start [@media_(max-width:720px)]:flex-col [@media_(max-width:720px)]:gap-[10px] [@media_(max-width:720px)]:[&>p]:text-left project-page__section-heading--compact items-center mb-[14px]">
              <div><span>Database labels</span><h2>Linked parts</h2></div>
            </div>

            {labelQueryError || labelMutationError ? (
              <p role="alert" className="project-page__error mt-[12px] mr-0 mb-0 ml-0 text-[#df8f96] text-[12px] text-center project-overview-labels__error mt-0 mr-0 mb-[10px] ml-0 text-left">
                {labelQueryError || labelMutationError}
              </p>
            ) : null}

            <ProjectPartsTable
              links={labels}
              isLoading={projectPartsQuery.isPending}
              isError={projectPartsQuery.isError}
              selectable
              selectedLinkId={activeLinkId}
              showPoint
              searchPlaceholder="Search linked parts..."
              emptyTitle="No parts linked"
              emptyCopy="Linked inventory parts can be mapped to this model."
              onSelect={(link) => setSelectedLinkId(link.id)}
            />
          </section>
        </section>
      </main>
    </div>
  );
}

function UploadedProjectModel({ url, onClick }) {
  const gltf = useGLTF(url);

  return (
    <Center>
      <primitive object={gltf.scene} onClick={onClick} />
    </Center>
  );
}

function normalizePoint(point) {
  if (!Array.isArray(point) || point.length !== 3) {
    return null;
  }

  return point.map((value) => Number(value));
}

function createMissingPart(partId) {
  return {
    id: partId,
    name: `Part #${partId}`,
    type: "linked part",
    dimensions: {},
    notes: "This part is no longer available in inventory.",
  };
}
