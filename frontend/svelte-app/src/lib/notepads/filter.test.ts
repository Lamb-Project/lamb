import { expect, it } from 'vitest';
import { addRandom, aliasFor, insert, unlink, type Item, type Selection } from './filter';

const example: Selection = {
    alias: 'heat', from: 1, to: 2, mode: 'title',
    book: { id: 'a'.repeat(32), name: 'Équilibre thermique', page_count: 2, revision: 1,
        is_owner: true, is_shared: false, owner_name: 'Instructor',
        pages: [{title:'Two: hot',text:'Sensitive'}, {title:'Cold',text:'Ice'}] }
};

function next(items: Item[], changes: Partial<Selection> = {}) {
    const result = insert(items, {...example,...changes});
    if (result.error) throw Error(result.error);
    return result;
}

it('links the stable ID by a short name and never copies page text to the prompt', () => {
    const {items,marker} = next([]);
    expect(marker).toBe('{{PAGE:heat:Two: hot}}');
    expect(items[0].options.notepads).toEqual({heat:example.book.id});
    expect(JSON.stringify(items)).not.toContain('Sensitive');
    expect(next(items,{from:2,mode:'number'}).marker).toBe('{{PAGE:heat:2}}');
});

it('creates one random filter before a single page filter and keeps the existing IDs', () => {
    const {items:original} = next([]);
    const draw = next(original,{mode:'random'});
    expect(draw.marker).toBe('{{PAGE:heat:{{RANDOM:1-2}}}}');
    expect(draw.items.map(i=>i.type)).toEqual(['random','page']);
    expect(draw.items[1].id).toBe(original[0].id);
    expect(next(draw.items,{mode:'random'}).items).toEqual(draw.items);
    expect(original).toHaveLength(1);
    expect(addRandom(original).map(i=>i.type)).toEqual(['random','page']);
});

it('suggests a safe alias and reuses an existing reference', () => {
    const {items} = next([]);
    expect(aliasFor(example.book,[])).toBe('equilibre-thermique');
    expect(aliasFor(example.book,items)).toBe('heat');
    const other = {...example.book,name:'Heat',id:'b'.repeat(32)};
    expect(aliasFor(other,items)).toBe('heat-2');
    expect(insert(items,{...example,book:other}).error).toBe('notepadFilter.invalidAlias');
    const multiple = next(items,{alias:'other',book:other}).items;
    expect(unlink(multiple,0,'other')).toEqual(items);
    expect(unlink(items,0,'heat')).toEqual([]);
});

it('rejects invalid titles, ranges and aliases before applying the marker', () => {
    for (const alias of ['', 'one two', 'x:{', 'a'.repeat(65)])
        expect(insert([],{...example,alias}).error).toBe('notepadFilter.invalidAlias');
    for (const [from,to] of [[0,2],[2,1],[1,3],[1.5,2]])
        expect(insert([],{...example,mode:'random',from,to}).error).toBe('notepadFilter.invalidRange');
    const all = Array.from({length:20},(_,i) => ({...addRandom([])[0],id:String(i)}));
    expect(insert(all,example).error).toBe('notepadFilter.full');
});
