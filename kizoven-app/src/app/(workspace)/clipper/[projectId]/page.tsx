import { ProjectWorkspace } from "@/components/clipper/ProjectWorkspace";

interface ProjectPageProps {
  params: Promise<{ projectId: string }>;
}

export default async function ClipperProjectPage({ params }: ProjectPageProps) {
  const { projectId } = await params;
  return <ProjectWorkspace projectId={projectId} />;
}
