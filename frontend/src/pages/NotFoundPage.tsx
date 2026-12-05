import { Link } from "react-router";

import { EmptyState } from "@/components/ui";
import { useT } from "@/i18n";

export default function NotFoundPage() {
  const t = useT();
  return (
    <EmptyState
      title={t("notFound.title")}
      description={t("notFound.description")}
      action={<Link to="/" className="text-sm font-medium text-accent hover:underline">{t("notFound.back")}</Link>}
    />
  );
}
