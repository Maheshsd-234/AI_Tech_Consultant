import fs from "node:fs";
import path from "node:path";
import { CustomerEmail } from "@/types";

export function loadEmailsDataset(): CustomerEmail[] {
  const candidates = [
    path.resolve(process.cwd(), "data/emails.json"),
    path.resolve(process.cwd(), "task2-inbox-agent/data/emails.json"),
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) {
      return JSON.parse(fs.readFileSync(p, "utf-8")) as CustomerEmail[];
    }
  }
  throw new Error("Could not find data/emails.json");
}
