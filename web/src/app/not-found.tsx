import Link from "next/link";

export default function NotFound() {
  return (
    <p>
      There is no page at this address.{" "}
      <Link href="/" className="underline underline-offset-4">
        Back to runs
      </Link>
    </p>
  );
}
