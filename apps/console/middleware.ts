import { NextResponse, type NextRequest } from "next/server";

// Cheap pre-check; the API still validates the cookie on every call.
export function middleware(req: NextRequest) {
  if (!req.cookies.get("veriq_console")) {
    const url = req.nextUrl.clone();
    url.pathname = "/login";
    url.search = "";
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = { matcher: ["/", "/sessions/:path*", "/developers/:path*"] };
