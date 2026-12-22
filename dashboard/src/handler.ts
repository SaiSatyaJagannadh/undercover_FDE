import { createContext, useContext } from "react";
import type { Handler } from "./api";

export const HandlerContext = createContext<Handler | null>(null);

/** The signed-in handler, or null while it loads. */
export function useHandler(): Handler | null {
  return useContext(HandlerContext);
}
