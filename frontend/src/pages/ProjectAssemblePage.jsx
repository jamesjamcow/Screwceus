import { Suspense, useMemo } from "react";
import { useOutletContext } from "react-router-dom";
import { Center, OrbitControls, useGLTF } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";

import PartCard from "../components/parts/PartCard";
import { useProjectParts } from "../hooks/useDrive";
import { resolveApiAssetUrl } from "../lib/axios";
import { PART_FIELDS, formatPartValue } from "../lib/partSchema";

export default function ProjectAssemblePage() {
  const { project } = useOutletContext();
  const modelUrl = resolveApiAssetUrl(project.model_url);
  const projectPartsQuery = useProjectParts(project.id);
  const selectedLink = projectPartsQuery.data?.[0] ?? null;
  const selectedPart = selectedLink?.part ?? null;
  const inventorySummary = useMemo(
    () =>
      PART_FIELDS.map((field) => ({
        label: field.label,
        value: selectedPart ? formatPartValue(field.name, selectedPart[field.name]) : "No linked part",
      })),
    [selectedPart],
  );

  return (
    <div className="project-page min-h-full text-[#dddde0] project-assemble-page [@media_(max-width:980px)]:[&_aside]:grid [@media_(max-width:980px)]:[&_aside]:grid-cols-2 [@media_(max-width:720px)]:[&_aside]:grid-cols-1">
      <main className="project-page__inner my-0 mx-auto pt-[36px] pr-0 pb-[64px] pl-0 [@media_(max-width:720px)]:pt-[26px] [@media_(max-width:720px)]:pr-0 [@media_(max-width:720px)]:pb-[44px] [@media_(max-width:720px)]:pl-0 project-assemble-page__inner [@media_(max-width:720px)]:pt-[26px] [@media_(max-width:720px)]:pr-0 [@media_(max-width:720px)]:pb-[44px] [@media_(max-width:720px)]:pl-0">
        <div className="project-page__section-heading flex items-end justify-between gap-[40px] mb-[24px] [&>div>span]:block [&>div>span]:mb-[7px] [&>div>span]:text-[#64666c] [&>div>span]:text-[10px] [&>div>span]:font-[680] [&>div>span]:tracking-[.1em] [&>div>span]:uppercase [&_h1]:m-0 [&_h1]:text-[#eeeeef] [&_h1]:text-[22px] [&_h1]:font-[560] [&_h1]:tracking-[-.035em] [&_h1]:leading-[1.05] [&_h2]:m-0 [&_h2]:text-[#eeeeef] [&_h2]:text-[22px] [&_h2]:font-[560] [&_h2]:tracking-[-.035em] [&_h2]:leading-[1.05] [&_h2]:text-[17px] [&>p]:max-w-[430px] [&>p]:m-0 [&>p]:text-[#77797e] [&>p]:text-[12px] [&>p]:leading-[1.55] [&>p]:text-right [@media_(max-width:720px)]:items-start [@media_(max-width:720px)]:flex-col [@media_(max-width:720px)]:gap-[10px] [@media_(max-width:720px)]:[&>p]:text-left">
          <div><span>Assembly station</span><h1>Build sequence</h1></div>
          <p>Inspect the active assembly and verify its selected inventory record.</p>
        </div>

        <section className="project-assemble-grid grid gap-[20px] [@media_(max-width:980px)]:grid-cols-1">
          <article className="project-assemble-viewport-card project-overview-model__frame my-0 mx-auto w-full p-0 border-0 rounded-none bg-transparent">
            <div className="project-overview-model__viewport h-[430px] overflow-hidden border-0 rounded-none bg-transparent [@media_(max-width:720px)]:h-[300px]">
              {modelUrl ? (
                <Canvas camera={{ position: [2.6, 1.6, 2.5], fov: 45 }}>
                  <ambientLight intensity={0.7} />
                  <directionalLight position={[3, 3, 2]} intensity={1.2} />
                  <directionalLight position={[-3, 2, -1]} intensity={0.65} />
                  <Suspense fallback={null}>
                    <UploadedAssemblyModel url={modelUrl} />
                  </Suspense>
                  <OrbitControls enablePan={false} enableDamping dampingFactor={0.08} minDistance={1.7} maxDistance={5.2} />
                </Canvas>
              ) : (
                <div className="project-overview-model__empty h-full flex items-center justify-center p-[20px] text-[#707278] text-[12px] text-center">
                  Upload a GLB, GLTF, or GIB file when creating the project to view it here.
                </div>
              )}
            </div>
            <p className="project-overview-model__hint mt-[9px] mr-[3px] mb-[2px] ml-[3px] text-[#717278] text-[11px]">
              {modelUrl
                ? (project.model_filename || "Uploaded project model")
                : "No project model is attached yet."}
            </p>
          </article>

          <aside className="flex flex-col gap-5">
            <section className="project-assemble-schema overflow-hidden border border-[#2e3035] rounded-[9px] bg-[#151619] p-[18px] [&_h2]:text-[#eeeeef] [&_h2]:text-[16px] [&_h2]:font-[560]">
              <h2 className="text-[1.8rem] font-medium leading-none md:text-[1.55rem]">Part Schema</h2>
              <div className="mt-4 grid grid-cols-2 gap-x-5 gap-y-4 text-[1rem] md:grid-cols-2 xl:grid-cols-4 xl:gap-x-4 xl:text-[0.94rem]">
                {inventorySummary.map((item) => (
                  <div key={item.label}>
                    <p className="text-[#5f584d]">{item.label}</p>
                    <p className="mt-1 font-medium text-[#141414]">{item.value}</p>
                  </div>
                ))}
              </div>
            </section>

            {selectedPart ? (
              <PartCard
                part={selectedPart}
                badge={`#${selectedPart.id}`}
                preview={<MiniPartCardPreview />}
                className="rounded-[8px] border-[#bdb6a8] bg-[#f5f4f0]"
              />
            ) : (
              <div className="project-overview-empty min-h-[86px] grid place-items-center border border-dashed border-[#303136] rounded-[8px] text-[#71737a] bg-[#131416] text-[12px]">
                {projectPartsQuery.isPending ? "Loading linked parts..." : "No parts are linked to this project."}
              </div>
            )}
          </aside>
        </section>

        <div className="project-assemble-footer flex justify-end gap-[8px] mt-[18px]">
          <button
            type="button"
            className="project-page__button min-h-[32px] py-0 px-[13px] border border-[#35363b] rounded-[6px] text-[#c7c7ca] bg-[#1a1b1e] text-[12px] cursor-pointer [&:hover]:border-[#47494f] [&:hover]:text-[#fff] [&:hover]:bg-[#222327] [&:disabled]:opacity-[.5] [&:disabled]:cursor-not-allowed"
          >
            Done
          </button>
          <button
            type="button"
            className="project-page__button min-h-[32px] py-0 px-[13px] border border-[#35363b] rounded-[6px] text-[#c7c7ca] bg-[#1a1b1e] text-[12px] cursor-pointer [&:hover]:border-[#47494f] [&:hover]:text-[#fff] [&:hover]:bg-[#222327] [&:disabled]:opacity-[.5] [&:disabled]:cursor-not-allowed"
          >
            Skip
          </button>
        </div>
      </main>
    </div>
  );
}

function UploadedAssemblyModel({ url }) {
  const gltf = useGLTF(url);

  return (
    <Center>
      <primitive object={gltf.scene} />
    </Center>
  );
}


function MiniPartCardPreview() {
  return (
    <svg viewBox="0 0 180 180" aria-hidden="true" className="h-[76px] w-[76px] text-[#8db7d8]">
      <path d="M38 26 131 51v92l-93-25Z" fill="none" stroke="currentColor" strokeWidth="1.4" />
      <path d="m131 51 15-18v92l-15 18m-93-117 15-18 93 25" fill="none" stroke="#f2a34a" strokeWidth="1.4" />
      <path d="M38 89 131 114m-78-92v92" fill="none" stroke="currentColor" strokeWidth="1.1" opacity="0.88" />
      <circle cx="92" cy="89" r="2.5" fill="#202020" />
    </svg>
  );
}
