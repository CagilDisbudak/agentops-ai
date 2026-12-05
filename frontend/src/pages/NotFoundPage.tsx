import { Link } from "react-router";

import { EmptyState } from "@/components/ui";

export default function NotFoundPage() {
  return (
    <EmptyState
      title="Page not found"
      description="The address does not match any page of the dashboard."
      action={<Link to="/" className="text-sm text-accent hover:underline">Back to the overview</Link>}
    />
  );
}
