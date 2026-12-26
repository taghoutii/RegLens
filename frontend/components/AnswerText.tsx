import { type Block, type Inline, type ListBlock, parseAnswer } from "@/lib/citations";
import { useTexts } from "@/lib/i18n";
import type { SourceItem } from "@/lib/types";
import styles from "./AnswerText.module.css";
import { Masked } from "./Masked";

interface Picking {
  picked: string | null;
  onPick: (label: string) => void;
}

export function AnswerText({ text, sources, ...picking }: { text: string; sources: SourceItem[] } & Picking) {
  const blocks = parseAnswer(text, new Set(sources.map((s) => s.label)));
  return (
    <div className={styles.text}>
      <Blocks blocks={blocks} {...picking} />
    </div>
  );
}

function Blocks({ blocks, ...picking }: { blocks: Block[] } & Picking) {
  return blocks.map((block, i) =>
    block.type === "paragraph" ? (
      <p key={i}>
        <Inlines nodes={block.content} {...picking} />
      </p>
    ) : (
      <List key={i} list={block} {...picking} />
    ),
  );
}

function List({ list, ...picking }: { list: ListBlock } & Picking) {
  const items = list.items.map((item, i) => (
    <li key={i}>
      <Inlines nodes={item.content} {...picking} />
      <Blocks blocks={item.children} {...picking} />
    </li>
  ));
  return list.ordered ? <ol start={list.start}>{items}</ol> : <ul>{items}</ul>;
}

function Inlines({ nodes, picked, onPick }: { nodes: Inline[] } & Picking) {
  const t = useTexts();
  return nodes.map((node, i) => {
    switch (node.type) {
      case "text":
        return node.text;
      case "bold":
        return (
          <strong key={i}>
            <Inlines nodes={node.children} picked={picked} onPick={onPick} />
          </strong>
        );
      case "italic":
        return (
          <em key={i}>
            <Inlines nodes={node.children} picked={picked} onPick={onPick} />
          </em>
        );
      case "masked":
        return <Masked key={i} entity={node.entity} />;
      case "cite": {
        const name = node.pinpoint ? `${node.label} ${node.pinpoint}` : node.label;
        return (
          <button
            key={i}
            type="button"
            className={styles.chip}
            data-picked={picked === node.label}
            aria-label={t.showSource(name)}
            onClick={() => onPick(node.label)}
          >
            {name}
          </button>
        );
      }
    }
  });
}
