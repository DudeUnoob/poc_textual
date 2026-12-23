/** How well a name answers what was typed. Zero means it does not. Words may come in any order. */
export function score(query: string, text: string): number {
  const target = text.toLowerCase();
  let total = 1;
  for (const word of query.toLowerCase().split(/\s+/).filter(Boolean)) {
    const at = target.indexOf(word);
    if (at >= 0) {
      const starts = at === 0 || /[^a-z0-9]/.test(target[at - 1]);
      total += (starts ? 60 : 24) + word.length - at / 40;
      continue;
    }
    // "bstrp" still finds Bastrop: every letter, in order, not too far apart.
    let from = target.indexOf(word[0]);
    const first = from;
    for (const letter of word.slice(1)) if (from >= 0) from = target.indexOf(letter, from + 1);
    if (word.length < 3 || from < 0 || from - first > word.length * 2.5) return 0;
    total += 6;
  }
  return total;
}
