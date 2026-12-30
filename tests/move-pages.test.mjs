// Chạy: node tests/move-pages.test.mjs
import assert from 'node:assert/strict';
import { movePages } from '../js/utils/page-order.js';

const O = [0, 1, 2, 3, 4, 5, 6, 7];          // vị trí (0-based) -> trang gốc
let n = 0;
const eq = (name, got, want) => { assert.deepEqual(got, want, name); n++; console.log('ok', name); };
const bad = (name, fn) => { assert.throws(fn, RangeError, name); n++; console.log('ok', name); };

eq('về đầu', movePages(O, [4, 5], { type: 'start' }), [4, 5, 0, 1, 2, 3, 6, 7]);
eq('về cuối, không liền nhau', movePages(O, [0, 2], { type: 'end' }), [1, 3, 4, 5, 6, 7, 0, 2]);
eq('trước trang 2', movePages(O, [4, 5], { type: 'before', page: 2 }), [0, 4, 5, 1, 2, 3, 6, 7]);
eq('sau trang 7', movePages(O, [0, 1], { type: 'after', page: 7 }), [2, 3, 4, 5, 6, 0, 1, 7]);
eq('đảo ngược tại chỗ', movePages(O, [1, 3, 6], { type: 'reverse' }), [0, 6, 2, 3, 4, 5, 1, 7]);
eq('lặp trang + lộn xộn', movePages(O, [5, 4, 5, 4], { type: 'start' }), [4, 5, 0, 1, 2, 3, 6, 7]);
eq('đích trùng chỗ cũ (trước)', movePages(O, [2, 3], { type: 'before', page: 3 }), O);
eq('đích trùng chỗ cũ (sau)', movePages(O, [2, 3], { type: 'after', page: 4 }), O);
eq('đích nằm trong dải chọn', movePages(O, [1, 3], { type: 'before', page: 4 }), [0, 2, 1, 3, 4, 5, 6, 7]);
eq('1 trang', movePages(O, [7], { type: 'before', page: 1 }), [7, 0, 1, 2, 3, 4, 5, 6]);
eq('1 trang đảo ngược = giữ nguyên', movePages(O, [3], { type: 'reverse' }), O);
eq('order đã xáo: indices là VỊ TRÍ', movePages([3, 1, 0, 2], [0, 1], { type: 'end' }), [0, 2, 3, 1]);
eq('dải rỗng', movePages(O, [], { type: 'start' }), O);

const input = O.slice();
movePages(input, [6], { type: 'start' });
eq('không sửa mảng gốc', input, O);

const deleted = new Set([1, 4]);             // trang gốc đã đánh dấu xóa
const moved = movePages(O, [3, 4, 5], { type: 'start' });
eq('trang xóa vẫn trong order', moved, [3, 4, 5, 0, 1, 2, 6, 7]);
eq('trang xóa không sống lại', moved.filter((p) => !deleted.has(p)), [3, 5, 0, 2, 6, 7]);

bad('vị trí âm', () => movePages(O, [-1], { type: 'start' }));
bad('vị trí quá số trang', () => movePages(O, [8], { type: 'start' }));
bad('N = 0', () => movePages(O, [1], { type: 'before', page: 0 }));
bad('N quá số trang', () => movePages(O, [1], { type: 'after', page: 9 }));
bad('N không nguyên', () => movePages(O, [1], { type: 'after', page: 1.5 }));
bad('kiểu đích lạ', () => movePages(O, [1], { type: 'middle' }));

const big = Array.from({ length: 5000 }, (_, i) => i);
const r = movePages(big, big.slice(1000, 3000), { type: 'end' });
eq('5000 trang: đủ, không trùng', [r.length, new Set(r).size, r[1000], r[4999]], [5000, 5000, 3000, 2999]);

console.log(`PASS ${n}/${n}`);
