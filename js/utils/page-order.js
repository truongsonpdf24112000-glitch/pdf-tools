// js/utils/page-order.js — Biến đổi thứ tự trang (thuần, không DOM).

/**
 * Chuyển nhiều trang cùng lúc. Không sửa mảng đầu vào, O(n log n).
 * @param {number[]} order    thứ tự hiện tại (vị trí -> trang gốc)
 * @param {number[]} indices  các VỊ TRÍ (0-based) trong order; trùng được bỏ
 * @param {{type:'start'|'end'|'before'|'after'|'reverse', page?:number}} target
 *        page = số thứ tự đang hiển thị (1-based), tính TRƯỚC khi chuyển
 * @returns {number[]} thứ tự mới
 */
export function movePages(order, indices, target) {
  const n = order.length;
  const valid = (v, min, max) => Number.isInteger(v) && v >= min && v <= max;
  const sel = [...new Set(indices)].sort((a, b) => a - b);
  if (!sel.every((i) => valid(i, 0, n - 1))) throw new RangeError(`Vị trí trang ngoài 1-${n}`);

  const { type, page } = target;
  if (!['start', 'end', 'before', 'after', 'reverse'].includes(type)) {
    throw new RangeError(`Kiểu chuyển không hợp lệ: ${type}`);
  }
  if ((type === 'before' || type === 'after') && !valid(page, 1, n)) {
    throw new RangeError(`Trang đích phải từ 1 đến ${n}`);
  }

  if (type === 'reverse') {
    const out = order.slice();
    sel.forEach((pos, k) => { out[pos] = order[sel[sel.length - 1 - k]]; });
    return out;
  }

  const picked = new Set(sel);
  const block = sel.map((i) => order[i]);
  const rest = order.filter((_, i) => !picked.has(i));
  let at = type === 'start' ? 0 : rest.length;
  if (type === 'before' || type === 'after') {
    const cut = type === 'before' ? page - 1 : page;     // ranh giới trong order cũ
    at = cut - sel.filter((i) => i < cut).length;        // đổi sang ranh giới trong rest
  }
  return rest.slice(0, at).concat(block, rest.slice(at));
}
