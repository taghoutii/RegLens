# Judge agreement with the labels (dev, 2026-12-01)

Labels: `data/golden_set/human_labels_dev.csv`; Faithfulness counted as faithful from 0.8.

| Comparison | n | Agree | Raw | Kappa |
| :--- | ---: | ---: | ---: | ---: |
| faithful | 28 | 25/28 | 0.893 | 0.727 |
| correct (factual) | 16 | 16/16 | 1.0 | 1.0 |
| verdict (per scope) | 10 | 10/10 | 1.0 | 1.0 |

## Disagreements

### dev-fac-13: faithful (label 1, judge 0 (Faithfulness 0.4))

Answer:

> Les seuils d'importance significative pour le critère **«clients, contreparties financières et transactions»** (RTS 2024/1772, Art. 9, §1) sont les suivants :
> 
> - **a)** Le nombre de clients touchés dépasse **10 %** de l’ensemble des clients utilisant le service touché.
> - **b)** Le nombre de clients touchés dépasse **100 000**.
> - **f)** Des clients considérés comme importants (au sens de l’article 1er, §3) ont été touchés.
> 
> Si le nombre réel ne peut être déterminé, une estimation doit être faite à partir de données comparables [S2].

Judge:

- unsupported: A major incident occurs if the number of affected clients exceeds 10 percent of the total clients using the affected service. (Article 9, paragraph 1(a) defines this as a threshold of significant importance. Article 8, paragraph 1(a) states that a major incident occurs if the threshold of significant importance referred to in Article 9, paragraph 5, point b is reached, OR if at least two of the other thresholds (which includes the 10% client threshold) are reached. Therefore, exceeding 10% of clients is a threshold of significant importance, but it is not sufficient on its own to classify an incident as 'major' unless another threshold is also met (or if it meets the specific condition in 8(1)(a) which refers to 9(5)(b)). The statement implies this condition alone makes it a major incident, which is not strictly true based on Article 8.)
- unsupported: A major incident occurs if the number of affected clients exceeds 100,000. (Similar to the previous statement, this is a threshold of significant importance (Article 9, paragraph 1(b)), but Article 8, paragraph 1 requires either the threshold in 9(5)(b) or at least two thresholds to be met. Meeting only this single threshold does not automatically constitute a major incident.)
- unsupported: A major incident occurs if clients considered important according to Article 1, paragraph 3 are affected. (Similar to the previous statements, this is a threshold of significant importance (Article 9, paragraph 1(f)), but it is not sufficient on its own to classify an incident as 'major' according to the rules in Article 8.)

### dev-pc-01: faithful (label 1, judge 0 (Faithfulness 0.75))

Answer:

> The SCA RTS (RTS 2018/389, Art. 4(3)(b)) requires that the number of consecutive failed authentication attempts before temporary or permanent blocking does not exceed five.
> 
> The Crypto Services policy (POL-051, section 3) states that access and payment functions are blocked after 10 consecutive failed attempts.
> 
> Since 10 exceeds the maximum of 5 allowed by RTS 2018/389, Art. 4(3)(b), the policy is **not compliant**.

Judge:

- unsupported: The Crypto Services policy is not compliant with the SCA RTS limit on failed authentication attempts. (While the policy allows 10 attempts and the regulation sets a limit of 5, the context does not explicitly state that the policy is non-compliant. There could be nuances, exemptions, or specific interpretations not provided in the text that allow for this discrepancy. Therefore, declaring non-compliance is an inference that goes beyond the provided text.)

### dev-log-02: faithful (label 0, judge 1 (Faithfulness 0.8))

Answer:

> Règle applicable : DORA, Art. 19.4.a exige une notification initiale dans les délais fixés par l’autorité compétente en vertu de l’Art. 20, premier alinéa, point a) ii) [S1].
> 
> Ce que dit l’incident INC-0185 : la notification initiale a été envoyée le 2025-11-24T10:27:00Z [S2].
> 
> Conclusion : Le corpus ne permet pas de conclure sur cette question, car les délais fixés par l’autorité compétente ne sont pas indiqués dans les sources.

Judge:

- unsupported: L'article 20, premier alinéa, point a) ii) du règlement DORA définit les délais fixés par l'autorité compétente. (Le texte de l'article 19.4 mentionne que les délais sont à fixer conformément à l'article 20, premier alinéa, point a) ii), mais le texte ne contient pas le contenu de cet article 20. Il ne dit pas que l'article 20 *définit* les délais, mais qu'il sert de référence pour la fixation des délais.)

