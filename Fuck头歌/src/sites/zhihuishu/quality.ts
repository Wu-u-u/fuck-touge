/** 清晰度菜单排序：优先流畅，其次最低分辨率。 */
export const qualityRank = (text: string): number | null => {
  const value = text.replace(/\s+/g, " ").trim();
  if (value === "流畅") return 0;
  const match = value.match(/^(\d{3,4})\s*[pP]$/);
  return match ? Number(match[1]) : null;
};

export const bestQualityIndex = (texts: string[]): number => {
  let best = -1;
  let bestRank = Infinity;
  for (let i = 0; i < texts.length; i++) {
    const rank = qualityRank(texts[i]);
    if (rank !== null && rank < bestRank) {
      best = i;
      bestRank = rank;
    }
  }
  return best;
};
