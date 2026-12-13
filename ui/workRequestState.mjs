// Resume the immutable run configuration. Current edits are for a new run.
export function resumeProfiles(saved,current){
 return Object.fromEntries(Object.entries(saved).map(([role,profile])=>{
  const now=current[role]||{};
  const sameConnection=(!profile.service_kind||profile.service_kind===now.service_kind)&&(!profile.protocol||profile.protocol===now.protocol)&&['backend','model','base_url'].every(k=>(profile[k]||'')===(now[k]||''));
  return [role,{...profile,...(sameConnection&&now.api_key?{api_key:now.api_key}:{})}];
 }));
}
