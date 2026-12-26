import type { Inline } from "@/lib/citations";
import { parsePassage } from "@/lib/citations";
import { maskedLabel, useTexts } from "@/lib/i18n";
import ui from "./ui.module.css";

/** Personal data removed by the masker: a small tag instead of "<PERSON>". */
export function Masked({ entity }: { entity: string }) {
  return <span className={ui.masked}>{maskedLabel(entity, useTexts())}</span>;
}

/** Text of the corpus (passages, titles), with its masked placeholders as tags. */
export function Passage({ text }: { text: string }) {
  return <PassageNodes nodes={parsePassage(text)} />;
}

function PassageNodes({ nodes }: { nodes: Inline[] }) {
  return nodes.map((node, i) => {
    if (node.type === "masked") return <Masked key={i} entity={node.entity} />;
    if (node.type === "bold")
      return (
        <strong key={i}>
          <PassageNodes nodes={node.children} />
        </strong>
      );
    return node.type === "text" && node.text;
  });
}
