# Grading guide: the 15 label items

Grade each label from its photos alone, before you see any AI result, and without looking at the other grader's column.

For every item, write one word in your column of `grades.csv` (you can type just the first letter):

- **fine**: the item is on the label, you can read it, and it meets the rule below.
- **missing**: the item is not on the label, or it breaks the rule below.
- **unclear**: something is printed there, but you cannot read it in the photo (blurred, shiny, folded or cut off).

If you are unsure, pick the grade you think is right and write why in `notes`.

| Item | Fine when the label shows | Watch out for |
|---|---|---|
| `name_front` | The food's own name on the front, such as "Mango Pickle" or "Sambar Powder". | Only a brand name on the front is **missing**. |
| `ingredients` | A list of ingredients. | A one-ingredient food (such as chilli powder) is **fine** without a list. |
| `nutrition` | A nutrition table per 100 g with energy, protein, carbohydrate, sugars and fat. | Spices, spice mixes, curry powders and herbs are **fine** without one. A masala eaten straight, like chaat masala, needs one. A table without one of the five is **missing**. |
| `veg_mark` | The green veg symbol (a green square with a green dot) or the brown non-veg symbol (a brown square with a triangle). | The words "pure veg" without the symbol are **missing**. |
| `additives` | No additive at all, or each additive with its class and its name or INS number, such as "Preservative (INS 211)". | An additive without its class, or a class without the name or number, is **missing**. This counts even when the additive is written inside the ingredient list. |
| `address` | "Manufactured by", "Marketed by", "Mfd. by" or "Packed by", then the business name and full address with a 6-digit PIN code. | No such words before the name: **missing**. No PIN code: **unclear**. |
| `fssai` | The FSSAI logo and the full 14-digit licence or registration number. | No logo, or no number: **missing**. If you cannot read exactly 14 digits: **unclear**. |
| `net_qty` | The net weight or volume with its unit: g, kg, ml or l. | A number without a unit is **missing**. |
| `mrp` | The MRP with a price, such as "MRP Rs 90". | |
| `consumer_care` | A phone number or email for complaints. | A "customer care" line with no phone or email is **unclear**. |
| `batch` | A batch, lot or code number. | |
| `dates` | A use-by or expiry date, and a packing or manufacture date. | "Best before" alone is **missing**. |
| `storage` | Storage words, such as "Store in a cool, dry place". | No storage words at all: **unclear**. |
| `allergens` | Either none of the allergen groups in the ingredients, or a "Contains: ..." line naming them. | The groups: wheat and other cereals with gluten, crustaceans, egg, fish, peanuts and tree nuts, milk, soy, and sulphite. Sulphite listed without a "Contains" line is **unclear** (it depends on the amount). Oils made from these foods, such as groundnut oil or soybean oil, need no "Contains" line (FSSAI Reg 5(14)). Any other group without the line is **missing**. |
| `language` | The required details in English or Hindi. | Other languages may be added. Only another language, such as Telugu alone, is **missing**. |

When both of you have graded a label, sit together. Wherever your two grades differ, look at the photos again, agree on one grade and write it in `agreed`.
