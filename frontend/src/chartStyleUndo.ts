export type StyleChange<T>={before:T;after:T};

function isRecord(value:unknown):value is Record<string,unknown>{
  return Boolean(value&&typeof value==='object'&&!Array.isArray(value));
}

function revert(before:unknown,after:unknown,current:unknown):unknown{
  if(Object.is(before,after))return current;
  if(Object.is(after,current))return before;
  const values=[before,after,current];
  if(!values.some(isRecord)||!values.every(value=>value===undefined||isRecord(value)))return current;
  const previous=isRecord(before)?before:{};
  const applied=isRecord(after)?after:{};
  const edited=isRecord(current)?current:{};
  const keys=new Set([...Object.keys(previous),...Object.keys(applied),...Object.keys(edited)]);
  const restored=Object.fromEntries([...keys].flatMap(key=>{
    const value=revert(
      Object.hasOwn(previous,key)?previous[key]:undefined,
      Object.hasOwn(applied,key)?applied[key]:undefined,
      Object.hasOwn(edited,key)?edited[key]:undefined,
    );
    return value===undefined?[]:[[key,value]];
  }));
  return before===undefined&&!Object.keys(restored).length?undefined:restored;
}

export function undoChartStyle<T extends object>(change:StyleChange<T>,current:T):T{
  return revert(change.before,change.after,current) as T;
}
