import { AccessGuardState } from "@/components/guards/AccessGuardState";

export default function ForbiddenPage() {
  return <AccessGuardState variant="forbidden" />;
}
