import { describe, expect, it } from 'vitest';
import { groupRows, identify, promotion } from '../ptResults';
import type { Row } from '@/services/ptApi';

function row(id:string, title:string, category='movie', imdbId?:string) {
  return { id, title, category, imdbId, infoHash:'same' } as Row;
}
describe('PT result grouping',()=>{
  it('keeps sources, separates remakes and series, leaves non-media flat',()=>{
    const rows = [row('a','Orange.2024.1080p'),row('b','Orange (2024) 2160p'),
      row('c','Orange 1998'),row('d','Orange 2024 S01E01','tv'),row('e','Orange 2024 S02','tv'),
      row('f','Orange 2024','music'),row('g','Orange','anime')];
    expect(groupRows(rows,{}).map(g=>g.rows.map(r=>r.id))).toEqual([['a','b'],['c'],['d','e'],['f','g']]);
  });
  it('uses media identity across languages and avoids ambiguous title-only grouping',()=>{
    const rows=[row('a','Orange','movie','tt1234567'),row('b','橙子','movie','tt1234567'),
      row('c','Orange'),row('d','Orange')];
    expect(groupRows(rows,{})).toHaveLength(3);
    expect(groupRows(rows,{[identify(rows[0]!).key]:{tmdbId:'42'},[identify(rows[2]!).key]:{tmdbId:'42'}})).toHaveLength(2);
  });
  it('groups explicit TV seasons without a year while retaining episode titles',()=>{
    const tv = [row('a','Orange.S01E03.1080p','tv'),row('b','Orange S02 720p','tv')];
    expect(groupRows(tv,{})[0]?.rows).toEqual(tv);
  });
  it('never interprets missing or expired promotions as free',()=>{
    const item = {...row('a','Orange'),downloadFactor:0,uploadFactor:2};
    expect(promotion(item,1)).toBe('2×Free');
    expect(promotion({...item,uploadFactor:null},1)).toBe('unknown');
    expect(promotion({...item,uploadFactor:null,siteType:'public'},1)).toBe('public');
    expect(promotion({...item,promotionExpireTime:1},2)).toBe('expired');
  });
});
