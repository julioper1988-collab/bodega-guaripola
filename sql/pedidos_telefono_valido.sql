-- Aplicado en Supabase. Número de WhatsApp obligatorio y completo al pedir online.
-- Acepta celular de Paraguay (09XXXXXXXX, +595 9XXXXXXXX o 9XXXXXXXX) y lo guarda como 09XXXXXXXX;
-- un número extranjero solo con + (8 a 15 dígitos). Cualquier otro se rechaza (ej: +59598195868, le falta un dígito).
create or replace function public.pedidos_tel_valido(p text)
returns text language plpgsql immutable set search_path = public as $$
declare d text := regexp_replace(coalesce(p,''), '[^0-9]', '', 'g');
begin
  if d ~ '^09[0-9]{8}$' then return d; end if;
  if d ~ '^5959[0-9]{8}$' then return '0' || substr(d, 4); end if;
  if d ~ '^9[0-9]{8}$' and left(trim(p),1) <> '+' then return '0' || d; end if;
  if left(trim(p),1) = '+' and d !~ '^595' and length(d) between 8 and 15 then return '+' || d; end if;
  return null;
end $$;
-- pedidos_crear(): el control «length(v_tel) < 6» se reemplazó por pedidos_tel_valido() y el número se guarda normalizado.
