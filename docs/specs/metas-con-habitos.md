# Spec: Metas con hábitos (épica 17, fase 1)

> Base: Habit Tracker 1.34.1 · Escrito el 2026-12-27 · Versión propuesta: **1.39.0**
> Estado: **plan, sin programar.** Lo que falta decidir está en *Por decidir*.

## El problema

Hoy la app dice qué días se cumplió cada hábito, pero no para qué. "Leer" y "Ejercicio" no saben que
sirven para "Leer 10 libros" o "Bajar de peso", y no hay dónde ver cuánto se ha avanzado.

Una **meta** agrupa hábitos y muestra su avance. Los hábitos siguen igual: se marcan sí o no.

## Lo que ya estaba decidido (2026-09-23 y 2026-09-30, BACKLOG 17)

- Los hábitos no cambian de tipo, ni la racha, los escudos o los días de descanso.
- Tres formas de meta: **solo hábitos**, **contador** ("3 de 10 libros") y **medición** ("81 kg, te
  faltan 6").
- El avance se dice primero en días; el porcentaje, como mucho de apoyo.
- Las metas se crean y editan desde Configuración. La rejilla del mes no cambia.
- Plantillas escritas a mano primero. Las sugerencias con IA quedan en espera, fuera de este plan.
- Son parte del módulo *Hábitos y metas*: apagarlo las oculta y no borra nada.
- Salud: bienestar general, sin dietas, calorías ni fármacos.

## Qué se ve

### En Configuración › Metas (página nueva del menú de desglose)

La lista de metas activas, con una línea de avance cada una; debajo, *Cumplidas y archivadas*. Al
tocar una se abre su detalle: sus hábitos, el avance de cada uno, lo anotado (con borrar) y *Editar*,
*Dar por cumplida*, *Archivar* y *Borrar*.

### Crear una meta, en cuatro pasos

1. **¿Qué quieres lograr?** Las plantillas, y *Otra meta* para empezar en blanco.
2. **Hábitos sugeridos**, cada uno con por qué ayuda y cuántos días a la semana. Se eligen y se ajustan.
   Uno que ya existe se reutiliza: no se duplica.
3. **¿Cómo la mides?** Solo hábitos, contador o medición, con su meta y su fecha límite, opcional.
4. **Revisar y crear.** Nada se guarda antes de este paso; al confirmar se crea todo junto o nada.

### Cada día, en el panel del día

Una línea corta debajo de cada hábito que pertenece a una meta:

```
● Ejercicio                              ✎
  Bajar de peso · 3 de 4 días esta semana
● Leer                                   ✎
  Leer 10 libros · 3 de 10            [+1]
```

En un contador, **+1** anota desde ahí; en una medición, **Anotar** pide el valor. La línea solo sale
si hay metas: quien no las usa no ve ningún cambio. Es la misma línea que la entrada 54 usa para
"Tesis 40 de 60 min": si un hábito tiene las dos cosas, van juntas.

## Cómo se calcula el avance

Lo calcula siempre el backend (`backend/goals.py`), con la fecha local del cliente
(`resolve_client_today()`). El navegador solo lo pinta.

| Forma | Avance |
|---|---|
| Solo hábitos | Días de esta semana de cada hábito contra los que pide la meta, y días cumplidos desde que empezó |
| Contador | Suma de lo anotado contra la meta: "3 de 10 libros" |
| Medición | Último valor, y cuánto falta: "81 kg, te faltan 6". El sentido sale de comparar el inicio con la meta |

- **Día cumplido de una meta:** se marcó al menos uno de sus hábitos. Es la misma regla que ya usa la
  racha (`MIN_HABITS_FOR_DONE_DAY = 1`).
- **La semana** va de lunes a domingo, como en Reportes. Un día de descanso, vacaciones o festivo que se
  descansa no cuenta como falla.
- **La meta no toca la racha.** Lee `habit_entries` y no escribe ahí.
- **Al llegar a la meta** la app lo celebra y ofrece *Dar por cumplida*. No se cierra sola: a veces se
  quiere seguir.
- **Pasarse no resta.** Un contador puede quedar en "12 de 10".

### Mensajes de ánimo

Escritos a mano, según el avance: al empezar, 25 %, 50 %, 75 % y meta cumplida; y uno para retomar
cuando pasó una semana sin marcar ninguno de sus hábitos. Una meta de solo hábitos sin fecha límite
no tiene porcentaje: usa sus días cumplidos (7, 30 y 100).

El tono es el de `docs/referencias.md`: describen y proponen el siguiente paso, nunca culpan. Faltar
un día no deshace un hábito (Lally et al., 2010) y culparse del corte hace abandonar (Silverman y
Barasch, 2023).

## Datos

Tres tablas nuevas, que crea `create_all()`. **Sin migración.**

| Tabla | Columnas |
|---|---|
| `goals` | `user_id`, `name`, `kind` (`habits` · `counter` · `measure`), `unit`, `start_value`, `target_value`, `start_date`, `due_date`, `status` (`active` · `done` · `archived`), `completed_on`, `template`, `order`, `created_at` |
| `goal_habits` | `user_id`, `goal_id`, `habit_id`, `days_per_week` (1 a 7), `minimum_text` ("15 minutos al día"), `order`. Única por meta y hábito |
| `goal_entries` | `user_id`, `goal_id`, `entry_date` (fecha local), `value`, `created_at` |

- **Los valores se guardan como enteros, en centésimas** (81.5 kg = 8150), por la misma razón que el
  dinero va en centavos: sumar decimales arrastra errores.
- **El mínimo recomendado vive en `goal_habits`** y no en `habits`: así no se toca una tabla existente.
  Es solo una guía. Si el hábito tiene una regla de la entrada 54, se enseña el mínimo de la regla.
- **Contador:** cada +1 es una fila, y se puede borrar. **Medición:** un valor por día; anotar otra vez
  ese día lo reemplaza.
- Un hábito puede estar en varias metas. Una meta lleva al menos un hábito.
- **Ocultar un hábito** lo deja en su meta, en gris. **Borrarlo** lo quita de sus metas, y
  `delete-impact` avisa de cuáles. Hoy borrar un hábito son dos llamadas (`delete-habit` y
  `DELETE /definitions/{id}`): la limpieza va en la segunda, que es la que quita la definición.
- **Borrar una meta** borra lo anotado en ella, con confirmación. Sus hábitos y sus días se quedan.

## API

Un router nuevo, `backend/routers/goals.py`, bajo `/api/goals`:

| Ruta | Qué hace |
|---|---|
| `GET /api/goals?today=` | Las metas con su avance ya calculado |
| `POST /api/goals` | Crea la meta, sus vínculos y los hábitos nuevos en una sola transacción |
| `PATCH /api/goals/{id}` | Cambia sus datos, sus hábitos o su estado |
| `DELETE /api/goals/{id}` | La borra con lo anotado |
| `POST /api/goals/{id}/entries` | +1 o un valor medido |
| `DELETE /api/goals/{id}/entries/{entry_id}` | Quita algo anotado |

Todo filtra por `current_user.id`; una meta, un hábito o una anotación de otra cuenta responde 404.
Topes: 50 metas por cuenta, 20 hábitos por meta, nombre de 60 caracteres y unidad de 20.

## Frontend

- `goals.js`: la página de Metas, el asistente y la línea del panel del día.
- `goal-templates.js`: el catálogo, como datos. Sin tabla ni endpoint.
- Los dos necesitan su ruta en `main.py` y su `<script>` en `index.html`, después de `habits.js`.
- La página es una `settings-page` más, con `data-habits-only`, y el asistente usa `createDrillDown()`.
- `renderHabitPopoverButtons()` (`habits.js`) pinta la línea. Se carga y se limpia con `appDataHooks` y
  `appLogoutHooks`.

## Catálogo de plantillas

Todo se puede cambiar antes de crear. Los días por semana son un punto de partida, no una regla.

| Meta | Forma | Hábitos sugeridos (días por semana) |
|---|---|---|
| Hacer ejercicio | Solo hábitos | Caminar 30 min (5) · Fuerza (2) · Estirar 5 min (7) |
| Bajar de peso | Medición, kg | Moverme 30 min (5) · Verduras en la comida (7) · Dormir a mi hora (7) |
| Leer más | Contador, libros | Leer 15 min (7) · Dejar el libro a la vista (7) |
| Dejar de fumar | Solo hábitos | Hoy no fumé (7) · Usar mi plan para el antojo (7) · Salir a caminar (5) |
| Dormir mejor | Solo hábitos | Acostarme a la misma hora (7) · Sin pantallas 30 min antes (7) · Sin café por la tarde (7) |
| Aprender algo | Contador, lecciones | Estudiar 30 min (5) · Practicar lo de ayer (5) |
| Ahorrar | Contador, MXN | Anotar mis gastos (7) · Un día sin compras de más (2) |

**De dónde salen.** Caminar 30 min cinco días y fuerza dos días suman lo que la OMS recomienda para
adultos: al menos 150 min de actividad moderada por semana y fuerza 2 o más días. Los hábitos de
sueño son los que recomiendan los CDC: horario constante, pantallas fuera media hora antes y menos
cafeína por la tarde. "Dejar el libro a la vista" y "mi plan para el antojo" son señales de contexto
y planes si-entonces (Wood et al., 2005; Gollwitzer y Sheeran, 2006, ya en `docs/referencias.md`).
Los demás son sentido común y no se presentan como otra cosa.

**Salud.** *Bajar de peso* y *Dejar de fumar* llevan una línea fija que recomienda apoyo profesional.
La app nunca sugiere cuánto pesar ni en cuánto tiempo: ese número lo escribe la persona. No felicita
por bajar rápido ni por pasar de la meta.

**Por qué anotar el avance ayuda.** Un metaanálisis de 138 estudios encontró que vigilar el avance
mejora el logro de la meta (d = 0.40), y más si se registra por escrito (Harkin et al., 2016). Se
agrega a `docs/referencias.md` al programar, con la decisión que sostiene.

## Privacidad

El aviso de hoy dice que la app "no te pide datos sensibles (de salud…)". Una meta de peso **sí lo
pide**, así que ese texto dejaría de ser cierto.

- `privacidad.html` tiene que decir qué guardan las metas, y se anuncia con 📢.
- Falta decidir si una medición de salud pide consentimiento expreso (ver *Por decidir*). La ley pide
  consentimiento expreso para datos sensibles: el texto exacto hay que revisarlo antes de publicar.
- Las metas no se mandan a la IA de los reportes. El panel de administración no enseña nada de ellas.
- La descarga de datos y el borrado de la cuenta las incluyen solos, por llevar `user_id`.

## Cómo encaja con otras entradas

- **54, hábitos por tiempo (va antes).** Deja hecha la suma de minutos por día de un proyecto, grupo o
  etiqueta. La segunda entrega de este plan la reutiliza. Si la 54 no saliera antes, la fase 1
  funciona igual: solo la línea del día se haría aquí.
- **33, lugar.** La duración y el lugar por defecto de un hábito se deciden después de esta.
- **53, Logros (rama sin unir).** Ya reserva un origen `objective`: una meta cumplida podría crear un
  logro. `goals.status` y `completed_on` bastan para eso; aquí no se hace nada más.
- **23, escudo especial.** No se toca.

## Pasos para programarla (un solo PR)

1. Modelos, `backend/goals.py` con el cálculo y sus pruebas.
2. Router, esquemas, topes y aislamiento entre cuentas.
3. Página de Metas: lista, detalle, editar y anotar.
4. Asistente con el catálogo.
5. Línea en el panel del día, con +1 y *Anotar*.
6. Aviso de privacidad, `docs/referencias.md`, guía de uso, `CLAUDE.md` y CHANGELOG.

**Pruebas.** `tests/test_goals.py`: avance de las tres formas, sentido de la medición, semana con
descansos y festivos, fecha local, hábito oculto y borrado, crear todo o nada, y que la racha no
cambie. Un caso por ruta en `test_isolation.py`, topes en `test_limits.py`, y `test_data_export.py`
y `test_privacy.py` siguen pasando. `tests/ui/ui_goals.py`: crear desde una plantilla, anotar desde el
panel del día y que sin metas el panel sea igual que hoy.

## Segunda entrega (después, con la 54 hecha)

**Tiempo del tablero.** Enlazar una meta a un proyecto, grupo o etiqueta y ver "3 h de 5 h esta
semana", de solo lectura. Iría en una tabla nueva (`goal_time_sources`) y no en columnas de `goals`,
para que tampoco necesite migración.

## Por decidir

La 7 y la 8 del resumen también son de esta entrada: dónde se ve el avance (este plan usa la línea
junto al hábito) y si el tiempo del tablero espera a la segunda entrega (este plan lo deja para
después). La numeración sigue la del resumen.

17. **Días por semana de cada hábito en la meta.** a) Se eligen, de 1 a 7 (**recomendada**: "3 de 4 días
    esta semana" es justo con quien va al gimnasio tres veces; con "18 de 30 días" parecería que
    falla); b) todos los días, como la barra del mes: más simple.
18. **Mediciones de salud, como el peso.** a) Se piden con una casilla de consentimiento la primera vez,
    como en Finanzas, y se cambia el aviso (**recomendada**: es tu ejemplo original y deja claro qué se
    guarda); b) la fase 1 sale sin número en *Bajar de peso*, solo con sus hábitos: no toca datos de
    salud, pero no enseña "te faltan 6".

## Aceptación

- Crear "Leer 10 libros" desde su plantilla crea la meta y el hábito; tres +1 dicen "3 de 10".
- Una medición de 85 a 75 con 81 anotado dice que faltan 6; una que sube, como 5 a 10 km, también se
  calcula bien.
- La racha, los escudos y la barra del mes son idénticos con y sin metas.
- Sin metas, el panel del día se ve igual que hoy.
- Apagar *Hábitos y metas* las oculta; al encenderlo vuelven completas.

## Fuera de alcance

Sugerencias con IA, metas compartidas, recordatorios, hábitos de cantidad por día y dietas o calorías.

## Fuentes consultadas (2026-12-27)

- Harkin, B. et al. (2016). Does monitoring goal progress promote goal attainment? *Psychological
  Bulletin, 142*(2), 198–229: <https://doi.org/10.1037/bul0000025>
- OMS, actividad física en adultos: <https://www.who.int/initiatives/behealthy/physical-activity>
- CDC, sobre el sueño: <https://www.cdc.gov/sleep/about/index.html>
- Las demás están en [docs/referencias.md](../referencias.md).
