import { useTexts } from "@/lib/i18n";
import type { AggregationData } from "@/lib/types";
import styles from "./Counted.module.css";

/**
 * What a count counted, shown where the sources panel normally is.
 *
 * A count is not evidenced the way a quotation is. Forty-seven matching incidents do not fit
 * in five source slots, and showing five of them would suggest the answer rests on those
 * five. So the evidence here is the query: the criteria it resolved to, every matching id,
 * and the number of rows it ran over. The criteria matter most - a surprising count is
 * usually a different question than the reader had in mind, and this is what shows which one
 * was actually asked.
 */
export function Counted({ aggregation }: { aggregation: AggregationData }) {
  const t = useTexts();
  const { record, count, criteria, matched, total_rows } = aggregation;
  const fields = Object.entries(criteria);
  return (
    <aside aria-label={t.counted} className={styles.counted}>
      <h2 className={styles.title}>{t.counted}</h2>
      <div className={styles.card}>
        <p className={styles.count}>{count}</p>
        <p className={styles.of}>
          {t.countedOf(count, total_rows)} {t.records(record, total_rows)}
        </p>
        <dl className={styles.criteria}>
          {fields.length === 0 ? (
            <p className={styles.none}>{t.noCriteria}</p>
          ) : (
            fields.map(([field, value]) => (
              <div className={styles.criterion} key={field}>
                <dt className={styles.field}>{t.criterion(field)}</dt>
                <dd className={styles.value}>
                  {typeof value === "boolean" ? (value ? t.yes : t.no) : value}
                </dd>
              </div>
            ))
          )}
        </dl>
      </div>
      {matched.length > 0 && (
        <div className={styles.card}>
          <h3 className={styles.matchedTitle}>
            {t.matched} ({matched.length})
          </h3>
          <div className={styles.ids}>
            {matched.map((id) => (
              <span className={styles.id} key={id}>
                {id}
              </span>
            ))}
          </div>
        </div>
      )}
      <p className={styles.note}>{t.countedNote}</p>
    </aside>
  );
}
