// Веб-интерфейс автопарка. Все запросы идут через шлюз (/api/...).

let session = JSON.parse(sessionStorage.getItem("session") || "null");
let vehicles = [];
let drivers = [];
let people = {};

// Логин -> ФИО сотрудника
function who(login) {
  return people[login] || login || "-";
}

async function loadPeople() {
  const list = await api("GET", "users");
  people = Object.fromEntries(list.map((user) => [user.login, user.name]));
}

const $ = (id) => document.getElementById(id);

// ---------- Общие функции ----------

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (session) options.headers["Authorization"] = "Bearer " + session.token;
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/" + path, options);
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && session) logout();
  if (!response.ok) throw new Error(errorText(data));
  return data;
}

// Сервисы возвращают причину отказа в поле detail
function errorText(data) {
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) return "Проверьте заполнение полей: " + data.detail.map((item) => item.msg).join("; ");
  return "Не удалось выполнить действие";
}

function showMessage(text, success = false) {
  const box = $("message");
  box.textContent = text;
  box.className = success ? "message success" : "message";
  box.hidden = false;
  clearTimeout(showMessage.timer);
  showMessage.timer = setTimeout(() => (box.hidden = true), 10000);
}

// Текст из базы вставляем в страницу только через эту функцию, чтобы он не мог стать HTML-кодом
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}

// "2026-11-09T09:00:00+03:00" -> "09.11.2026 09:00"
function formatTime(value) {
  if (!value) return "-";
  const [date, time] = value.split("T");
  const [year, month, day] = date.split("-");
  return `${day}.${month}.${year} ${time.slice(0, 5)}`;
}

// "2026-11-09" -> "09.11.2026"
function formatDate(value) {
  if (!value) return "-";
  const [year, month, day] = value.split("-");
  return `${day}.${month}.${year}`;
}

// Время из ответа -> значение для поля datetime-local (время автопарка)
function toInput(value) {
  return value ? value.slice(0, 16) : "";
}

function badge(text, kind) {
  return `<span class="badge ${kind}">${text}</span>`;
}

function warningsList(items) {
  return items && items.length
    ? `<ul class="warnings">${items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : "";
}

function fillTable(bodyId, rows, columnsCount) {
  $(bodyId).innerHTML = rows.length
    ? rows.join("")
    : `<tr><td class="empty" colspan="${columnsCount}">Пока пусто</td></tr>`;
}

// {status: "active", driver_id: ""} -> "?status=active" (пустые значения пропускаем)
function queryString(params) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value)).toString();
  return query ? "?" + query : "";
}

// Выпадающий список: первый пункт с текстом first, выбранное значение по возможности сохраняется
function fillSelect(selectId, items, label, first = "все", keep = true) {
  const select = $(selectId);
  const current = select.value;
  select.innerHTML = `<option value="">${first}</option>` + items
    .map((item) => `<option value="${item.id}">${escapeHtml(label(item))}</option>`).join("");
  if (keep && items.some((item) => String(item.id) === current)) select.value = current;
}

const vehicleLabel = (vehicle) => `${vehicle.plate} · ${vehicle.model} (${vehicle.category})`;
const driverLabel = (driver) => `${driver.full_name} (${driver.categories.join(", ")})`;

// Пустое поле времени означает "сейчас"
function timeOrNull(value) {
  return value ? value : null;
}

// Закрытие окон кнопкой "Закрыть"
document.querySelectorAll("dialog [data-close]").forEach((button) =>
  button.addEventListener("click", () => button.closest("dialog").close()));

// ---------- Вход и выход ----------

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    session = await api("POST", "login", { login: $("login-name").value, password: $("login-password").value });
    sessionStorage.setItem("session", JSON.stringify(session));
    $("login-password").value = "";
    $("login-error").textContent = "";
    showApp();
  } catch (error) {
    session = null;
    $("login-error").textContent = error.message;
  }
});

function logout() {
  session = null;
  sessionStorage.removeItem("session");
  $("app").hidden = true;
  $("login-screen").hidden = false;
}
$("logout").addEventListener("click", logout);

const FIRST_TAB = { dispatcher: "bookings", mechanic: "orders", admin: "vehicles", manager: "reports" };

async function showApp() {
  try {
    await loadPeople();
  } catch (error) {
    people = {};
  }
  $("login-screen").hidden = true;
  $("app").hidden = false;
  $("user-name").textContent = session.name;
  // Формы и вкладки показываем только той роли, которой они разрешены
  document.querySelectorAll("[data-role]").forEach((element) => {
    element.hidden = element.dataset.role !== session.role;
  });
  openTab(FIRST_TAB[session.role] || "bookings");
}

// ---------- Вкладки ----------

const loaders = {
  bookings: loadBookings, trips: loadTrips, vehicles: loadFleet, drivers: loadFleet,
  orders: loadOrders, journal: loadJournal, reports: () => {},
};

async function openTab(name) {
  document.querySelectorAll(".tab").forEach((tab) => (tab.hidden = tab.id !== "tab-" + name));
  document.querySelectorAll("#tabs button").forEach((button) =>
    button.classList.toggle("active", button.dataset.tab === name));
  try {
    await loaders[name]();
  } catch (error) {
    showMessage(error.message);
  }
}

$("tabs").addEventListener("click", (event) => {
  if (event.target.dataset.tab) openTab(event.target.dataset.tab);
});

// Смена любого фильтра перезагружает свою вкладку
document.querySelectorAll("[data-reload]").forEach((input) =>
  input.addEventListener("change", () => openTab(input.dataset.reload)));

// ---------- Заявки клиентов ----------

const BOOKING_STATES = {
  new: badge("машина не назначена", "warn"),
  assigned: badge("назначена", "busy"),
  in_progress: badge("выполняется", "busy"),
  completed: badge("выполнена", "ok"),
  cancelled: badge("отменена", ""),
  expired: badge("не выполнена: время вышло", "bad"),
};

let bookingsCache = [];

async function loadBookings() {
  const date = $("booking-filter-date").value;
  bookingsCache = await api("GET", "trips/bookings" + queryString({
    status: $("booking-filter-status").value, date_from: date, date_to: date,
  }));
  const isDispatcher = session.role === "dispatcher";
  fillTable("bookings-body", bookingsCache.map((booking) => {
    const open = booking.status === "new" || booking.status === "assigned";
    let actions = "";
    if (isDispatcher && booking.status === "expired" && booking.vehicle_id) {
      actions += `<button class="small secondary" data-booking-start="${booking.id}" title="Если машина выехала вовремя, но не успели внести">Оформить выезд задним числом</button>`;
    }
    if (isDispatcher && open) {
      actions += `<button class="small" data-booking-edit="${booking.id}">${booking.status === "new" ? "Назначить" : "Изменить"}</button>`;
      if (booking.status === "assigned") actions += `<button class="small" data-booking-start="${booking.id}">Выпустить</button>`;
      actions += `<button class="small secondary" data-booking-cancel="${booking.id}">Отменить</button>`;
    }
    actions += `<button class="small secondary" data-booking-journal="${booking.id}">История</button>`;
    const mode = MODE_NAMES[booking.mode] ? `<div class="sub">${MODE_NAMES[booking.mode]}</div>` : "";
    const crew = (booking.vehicle_plate
      ? `${escapeHtml(booking.vehicle_plate)}<div class="sub">${escapeHtml(booking.driver_name)}` +
        (booking.co_driver_name ? `, ${escapeHtml(booking.co_driver_name)}` : "") + "</div>"
      : `<span class="sub">нужна категория ${booking.category}</span>`) + mode;
    const extra = booking.status === "cancelled" ? `<div class="sub">Причина: ${escapeHtml(booking.cancel_reason)}</div>`
      : booking.trip_id ? `<div class="sub">поездка №${booking.trip_id}</div>` : "";
    return `<tr><td>${booking.id}</td>
      <td>${escapeHtml(booking.client_name)}<div class="sub">${escapeHtml(booking.client_phone)}</div></td>
      <td>${escapeHtml(booking.purpose)}<div class="sub">категория ${booking.category}</div></td>
      <td>${formatTime(booking.planned_start)}<div class="sub">до ${formatTime(booking.planned_end)}</div></td>
      <td>${crew}</td>
      <td>${BOOKING_STATES[booking.status]}${extra}${warningsList(booking.warnings)}</td>
      <td><div class="actions">${actions}</div></td></tr>`;
  }), 7);
}

// Списки свободных машин и водителей на время [start, end) для категории
// Вид поездки и нужен ли второй водитель (для заявки и срочной поездки)
const MODE_NAMES = { single: "", team: "без остановок, 2 водителя", multiday: "многодневный рейс" };

function twoDrivers(mode, checkbox) {
  return mode === "team" || (mode === "multiday" && $(checkbox).checked);
}

async function suggest(start, end, category, vehicleSelect, driverSelect, excludeBooking, current = {},
                       coSelect = null, mode = "single", two = false) {
  if (!start || !end) {
    showMessage("Сначала укажите время начала и окончания");
    return;
  }
  const free = await api("GET", "trips/availability" + queryString({
    start, end, category, exclude_booking: excludeBooking, mode, two_drivers: two ? "true" : "",
  }));
  if (coSelect) {
    fillSelect(coSelect, free.drivers, driverLabel, `Второй водитель: ${free.drivers.length > 1 ? "назначить позже" : "свободных нет"}`, false);
    if (current.co_driver_id && free.drivers.some((d) => d.id === current.co_driver_id)) $(coSelect).value = current.co_driver_id;
  }
  fillSelect(vehicleSelect, free.vehicles,
    (vehicle) => vehicleLabel(vehicle) + (vehicle.warnings.length ? " (сейчас не допущена!)" : ""),
    `Машина: ${free.vehicles.length ? "назначить позже" : "свободных нет"}`, false);
  fillSelect(driverSelect, free.drivers, driverLabel,
    `Водитель: ${free.drivers.length ? "назначить позже" : "свободных нет"}`, false);
  if (current.vehicle_id && free.vehicles.some((v) => v.id === current.vehicle_id)) $(vehicleSelect).value = current.vehicle_id;
  if (current.driver_id && free.drivers.some((d) => d.id === current.driver_id)) $(driverSelect).value = current.driver_id;
}

// "Получится ли перевозка на это время?" Если нет - почему и какое время подойдёт
async function checkSlot(target) {
  const start = $(target.start).value, end = $(target.end).value;
  if (!start || !end) return showMessage("Сначала укажите время начала и окончания");
  const mode = target.mode(), two = target.two();
  const result = await api("GET", "trips/check-slot" + queryString({
    start, end, category: target.category(), exclude_booking: target.exclude, mode, two_drivers: two ? "true" : "",
  }));
  const box = $(target.box);
  box.hidden = false;
  const crewText = (slot) => escapeHtml(slot.driver.full_name) + (slot.co_driver ? ` и ${escapeHtml(slot.co_driver.full_name)}` : "");
  const slotText = (slot) => `${formatTime(slot.start)}-${formatTime(slot.end)} · ${escapeHtml(slot.vehicle.plate)}, ${crewText(slot)}`;
  const slotButton = (slot) => `<button type="button" class="small secondary" data-slot='${escapeHtml(JSON.stringify(slot))}'>${slotText(slot)}</button>`;
  if (result.fits) {
    box.className = "slot-box ok";
    box.innerHTML = `<b>Можно.</b> Свободны, например: ${escapeHtml(result.pair.vehicle.plate)} (${escapeHtml(result.pair.vehicle.model)}), ${two ? "водители" : "водитель"} ${crewText(result.pair)}.`;
    await suggest(start, end, target.category(), target.vehicle, target.driver, target.exclude, {
      vehicle_id: target.keep?.vehicle_id ?? result.pair.vehicle.id, driver_id: target.keep?.driver_id ?? result.pair.driver.id,
      co_driver_id: target.keep?.co_driver_id ?? result.pair.co_driver?.id,
    }, two ? target.co : null, mode, two);
  } else {
    box.className = "slot-box bad";
    let html = `<b>Не получится:</b> ${escapeHtml(result.reason)}.`;
    if (result.same_day.length) html += `<div>В этот же день можно: ${result.same_day.map(slotButton).join(" ")}</div>`;
    if (result.other_days.length) html += `<div>В это же время в другие дни: ${result.other_days.map(slotButton).join(" ")}</div>`;
    if (!result.same_day.length && !result.other_days.length) html += "<div>Свободного времени в ближайшие 2 недели не найдено.</div>";
    box.innerHTML = html;
  }
  box.querySelectorAll("[data-slot]").forEach((button) => button.addEventListener("click", async () => {
    const slot = JSON.parse(button.dataset.slot);
    $(target.start).value = slot.start.slice(0, 16);
    $(target.end).value = slot.end.slice(0, 16);
    await checkSlot(target);
  }));
}

const bookingTarget = {
  start: "booking-start", end: "booking-end", vehicle: "booking-vehicle", driver: "booking-driver",
  co: "booking-co-driver", box: "booking-check", category: () => $("booking-category").value,
  mode: () => $("booking-mode").value, two: () => twoDrivers($("booking-mode").value, "booking-two"),
};

// Показываем второго водителя только там, где он нужен или возможен
function updateModeFields() {
  const mode = $("booking-mode").value;
  $("booking-two-label").hidden = mode !== "multiday";
  $("booking-co-driver").hidden = !twoDrivers(mode, "booking-two");
  $("booking-check").hidden = true;
}
$("booking-mode").addEventListener("change", updateModeFields);
$("booking-two").addEventListener("change", updateModeFields);

$("booking-suggest").addEventListener("click", async () => {
  try {
    await checkSlot(bookingTarget);
  } catch (error) {
    showMessage(error.message);
  }
});
$("booking-category").addEventListener("change", () => {
  $("booking-check").hidden = true;
  fillSelect("booking-vehicle", [], vehicleLabel, "Машина: назначить позже");
  fillSelect("booking-driver", [], driverLabel, "Водитель: назначить позже");
});

$("booking-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  try {
    const booking = await api("POST", "trips/bookings", {
      client_name: form.get("client_name"),
      client_phone: form.get("client_phone"),
      purpose: form.get("purpose"),
      category: form.get("category"),
      planned_start: form.get("planned_start"),
      planned_end: form.get("planned_end"),
      mode: form.get("mode"),
      vehicle_id: form.get("vehicle_id") ? Number(form.get("vehicle_id")) : null,
      driver_id: form.get("driver_id") ? Number(form.get("driver_id")) : null,
      co_driver_id: bookingTarget.two() && form.get("co_driver_id") ? Number(form.get("co_driver_id")) : null,
    });
    event.target.reset();
    updateModeFields();
    showMessage(`Заявка №${booking.id} записана` + (booking.vehicle_plate ? `, назначена ${booking.vehicle_plate}` : ""), true);
    await loadBookings();
  } catch (error) {
    showMessage(error.message);
    // не получилось назначить - сразу показываем, какое время подойдёт
    checkSlot(bookingTarget).catch(() => {});
  }
});

let editedBooking = null;

async function openBookingDialog(booking) {
  editedBooking = booking;
  $("booking-dialog-title").textContent = `Заявка №${booking.id}: ${booking.client_name}, категория ${booking.category}`;
  $("edit-start").value = toInput(booking.planned_start);
  $("edit-end").value = toInput(booking.planned_end);
  $("edit-unassign").hidden = booking.status !== "assigned";
  $("edit-co-label").hidden = !(booking.mode === "team" || booking.co_driver_id);
  $("booking-dialog").showModal();
  await refreshDialogLists();
}

async function refreshDialogLists() {
  try {
    await checkSlot({
      start: "edit-start", end: "edit-end", vehicle: "edit-vehicle", driver: "edit-driver", box: "edit-check",
      co: "edit-co-driver", mode: () => editedBooking.mode,
      two: () => editedBooking.mode === "team" || Boolean(editedBooking.co_driver_id),
      category: () => editedBooking.category, exclude: editedBooking.id,
      keep: editedBooking.vehicle_id ? editedBooking : null,
    });
  } catch (error) {
    showMessage(error.message);
  }
}
$("edit-suggest").addEventListener("click", refreshDialogLists);

$("booking-edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const vehicleId = $("edit-vehicle").value, driverId = $("edit-driver").value;
  const body = { planned_start: $("edit-start").value, planned_end: $("edit-end").value };
  if (vehicleId && driverId) Object.assign(body, { vehicle_id: Number(vehicleId), driver_id: Number(driverId) });
  if (!$("edit-co-label").hidden && $("edit-co-driver").value) body.co_driver_id = Number($("edit-co-driver").value);
  else if (vehicleId || driverId) return showMessage("Выберите и машину, и водителя (или ни того, ни другого)");
  try {
    await api("PATCH", `trips/bookings/${editedBooking.id}`, body);
    $("booking-dialog").close();
    showMessage(`Заявка №${editedBooking.id} сохранена`, true);
    await loadBookings();
  } catch (error) {
    showMessage(error.message);
  }
});

$("edit-unassign").addEventListener("click", async () => {
  try {
    await api("PATCH", `trips/bookings/${editedBooking.id}`, { unassign: true });
    $("booking-dialog").close();
    showMessage(`С заявки №${editedBooking.id} сняты машина и водитель`, true);
    await loadBookings();
  } catch (error) {
    showMessage(error.message);
  }
});

document.addEventListener("click", async (event) => {
  const target = event.target;
  const find = (attr) => bookingsCache.find((b) => String(b.id) === target.dataset[attr]);
  try {
    if (target.dataset.bookingEdit) {
      await openBookingDialog(find("bookingEdit"));
    } else if (target.dataset.bookingStart) {
      startingBooking = find("bookingStart");
      $("start-form").reset();
      $("start-title").textContent = `Выпуск ${startingBooking.vehicle_plate} по заявке №${startingBooking.id}`;
      $("start-dialog").showModal();
    } else if (target.dataset.bookingCancel) {
      const reason = prompt("Причина отмены (например, клиент отказался):");
      if (!reason) return;
      await api("POST", `trips/bookings/${target.dataset.bookingCancel}/cancel`, { reason });
      showMessage("Заявка отменена", true);
      await loadBookings();
    } else if (target.dataset.bookingJournal) {
      $("journal-booking").value = target.dataset.bookingJournal;
      $("journal-kind").value = "";
      $("journal-from").value = $("journal-to").value = "";
      await openTab("journal");
    }
  } catch (error) {
    showMessage(error.message);
  }
});

let startingBooking = null;

$("start-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  try {
    const trip = await api("POST", `trips/bookings/${startingBooking.id}/start`, {
      at: timeOrNull(form.get("at")), medic: form.get("medic"), inspector: form.get("inspector"),
    });
    $("start-dialog").close();
    showMessage(`Машина выехала по заявке №${startingBooking.id}, поездка №${trip.id}`, true);
    await loadBookings();
  } catch (error) {
    showMessage(error.message);
  }
});

// ---------- Машины и водители ----------

async function loadFleet() {
  let status = { vehicles: {}, drivers: {} };
  [vehicles, drivers] = await Promise.all([
    api("GET", "fleet/vehicles" + queryString({ category: $("vehicle-filter").value })),
    api("GET", "fleet/drivers" + queryString({ category: $("driver-filter").value })),
  ]);
  // Если сервис поездок недоступен, справочник всё равно показываем
  try {
    status = await api("GET", "trips/status");
  } catch (error) {
    showMessage("Состояние машин может быть неточным: " + error.message);
  }
  const isAdmin = session.role === "admin";

  fillTable("vehicles-body", vehicles.map((vehicle) => {
    const info = status.vehicles[vehicle.id] || {};
    let state = badge("свободна", "ok");
    if (!vehicle.active) state = badge("списана", "");
    else if (info.on_trip) {
      state = badge(`в поездке №${info.on_trip.trip_id}`, "busy") +
        (info.on_trip.late_minutes ? ` ${badge(`опаздывает на ${info.on_trip.late_minutes} мин`, "bad")}` : "") +
        `<div class="sub">вернётся до ${escapeHtml(info.on_trip.planned_end || "-")}</div>`;
    } else if (info.problems && info.problems.length) state = badge("не допущена", "bad");
    const problems = vehicle.active ? warningsList(info.problems) : "";
    const to = info.km_to_next_to === undefined ? "-"
      : `<div class="sub">одометр ${info.odometer} км</div>` +
        `${info.km_to_next_to > 0 ? `через ${info.km_to_next_to} км` : "пробег превышен"}` +
        `<div class="sub">не позже ${formatDate(info.to_due_date)}</div>` +
        (info.to_soon ? badge("скоро ТО", "warn") : "");
    const action = isAdmin
      ? `<button class="small secondary" data-toggle="vehicles" data-id="${vehicle.id}" data-active="${vehicle.active}">
           ${vehicle.active ? "Списать" : "Вернуть"}</button>` : "";
    return `<tr><td>${escapeHtml(vehicle.plate)}</td><td>${escapeHtml(vehicle.model)}</td>
            <td>${vehicle.category}</td><td>${state}${problems}</td><td>${to}</td><td>${action}</td></tr>`;
  }), 6);

  fillTable("drivers-body", drivers.map((driver) => {
    const info = status.drivers[driver.id];
    let state = badge("свободен", "ok");
    if (!driver.active) state = badge("уволен", "");
    else if (info) state = badge(`в поездке №${info.on_trip.trip_id}`, "busy");
    const action = isAdmin
      ? `<button class="small secondary" data-toggle="drivers" data-id="${driver.id}" data-active="${driver.active}">
           ${driver.active ? "Уволить" : "Вернуть"}</button>` : "";
    const expired = driver.license_valid_until && driver.license_valid_until < new Date().toISOString().slice(0, 10);
    const license = formatDate(driver.license_valid_until) + (expired ? ` ${badge("истекли", "bad")}` : "");
    return `<tr><td>${escapeHtml(driver.full_name)}</td><td>${escapeHtml(driver.license_number)}</td>
            <td>${driver.categories.join(", ")}</td><td>${license}</td><td>${state}</td><td>${action}</td></tr>`;
  }), 6);
}

$("vehicle-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = Object.fromEntries(new FormData(event.target));
  if (!form.last_to_date) delete form.last_to_date;
  form.odometer_km = Number(form.odometer_km || 0);
  if (form.last_to_odometer_km) form.last_to_odometer_km = Number(form.last_to_odometer_km);
  else delete form.last_to_odometer_km;
  try {
    await api("POST", "fleet/vehicles", form);
    event.target.reset();
    showMessage("Машина добавлена", true);
    await loadFleet();
  } catch (error) {
    showMessage(error.message);
  }
});

$("driver-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  try {
    await api("POST", "fleet/drivers", {
      full_name: form.get("full_name"),
      license_number: form.get("license_number"),
      categories: form.getAll("cat"),
      license_valid_until: form.get("license_valid_until"),
    });
    event.target.reset();
    showMessage("Водитель добавлен", true);
    await loadFleet();
  } catch (error) {
    showMessage(error.message);
  }
});

// Кнопки "Списать" / "Уволить" / "Вернуть"
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-toggle]");
  if (!button) return;
  try {
    await api("PATCH", `fleet/${button.dataset.toggle}/${button.dataset.id}`,
      { active: button.dataset.active !== "true" });
    await loadFleet();
  } catch (error) {
    showMessage(error.message);
  }
});

// ---------- Поездки ----------

let tripsCache = [];

async function loadTrips() {
  const filters = queryString({
    status: $("trip-filter-status").value,
    vehicle_id: $("trip-filter-vehicle").value,
    driver_id: $("trip-filter-driver").value,
  });
  [vehicles, drivers, tripsCache] = await Promise.all([
    api("GET", "fleet/vehicles"), api("GET", "fleet/drivers"), api("GET", "trips/trips" + filters),
  ]);
  fillSelect("trip-vehicle", vehicles.filter((v) => v.active), vehicleLabel, "Машина…");
  fillSelect("trip-driver", drivers.filter((d) => d.active), driverLabel, "Водитель…");
  fillSelect("trip-co-driver", drivers.filter((d) => d.active), driverLabel, "Второй водитель…");
  // В фильтрах нужны и списанные машины, и уволенные водители: их поездки тоже есть в истории
  fillSelect("trip-filter-vehicle", vehicles, (vehicle) => vehicle.plate);
  fillSelect("trip-filter-driver", drivers, (driver) => driver.full_name);

  const isDispatcher = session.role === "dispatcher";
  fillTable("trips-body", tripsCache.map((trip) => {
    const active = trip.status === "active";
    const late = trip.late_minutes ? ` ${badge(`опоздание ${trip.late_minutes} мин`, active ? "bad" : "warn")}` : "";
    const returned = active ? badge("в поездке", "busy") : formatTime(trip.finished_at);
    const remarks = active ? "-" : (trip.defect ? badge("неисправность", "bad") + `<div class="sub">${escapeHtml(trip.defect)}</div>` : badge("нет", "ok"));
    const action = (active && isDispatcher ? `<button class="small" data-finish="${trip.id}">Принять машину</button>` : "") +
      `<button class="small secondary" data-waybill="${trip.id}">Путевой лист</button>`;
    const booking = trip.booking_id ? `<div class="sub">заявка №${trip.booking_id}</div>` : "";
    return `<tr><td>${trip.id}</td><td>${escapeHtml(trip.vehicle_plate)}</td><td>${escapeHtml(trip.driver_name)}${trip.co_driver_name ? `<div class="sub">и ${escapeHtml(trip.co_driver_name)}</div>` : ""}${MODE_NAMES[trip.mode] ? `<div class="sub">${MODE_NAMES[trip.mode]}</div>` : ""}</td>
            <td>${escapeHtml(trip.purpose)}${booking}</td><td>${formatTime(trip.started_at)}</td>
            <td><div class="sub">план ${formatTime(trip.planned_end)}</div>${returned}${late}</td>
            <td>${trip.distance_km ?? "-"}</td><td>${remarks}</td>
            <td>${escapeHtml(who(trip.created_by))} / ${escapeHtml(trip.finished_by ? who(trip.finished_by) : "-")}</td>
            <td><div class="actions">${action}</div></td></tr>`;
  }), 10);
}

$("trip-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  try {
    await api("POST", "trips/trips", {
      vehicle_id: Number(form.get("vehicle_id")),
      driver_id: Number(form.get("driver_id")),
      purpose: form.get("purpose"),
      at: timeOrNull(form.get("at")),
      planned_end: form.get("planned_end"),
      mode: form.get("mode"),
      co_driver_id: form.get("mode") !== "single" && form.get("co_driver_id") ? Number(form.get("co_driver_id")) : null,
      medic: form.get("medic"),
      inspector: form.get("inspector"),
    });
    event.target.reset();
    $("trip-co-driver").hidden = true;
    showMessage("Машина выпущена в поездку", true);
    await loadTrips();
  } catch (error) {
    showMessage(error.message);
  }
});

// Второй водитель в срочной поездке: обязателен без остановок, по желанию в многодневном рейсе
$("trip-mode").addEventListener("change", () => {
  $("trip-co-driver").hidden = $("trip-mode").value === "single";
  $("trip-co-driver").required = $("trip-mode").value === "team";
});

// Приём машины: пробег, время и замечания водителя
let finishingTrip = null;

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-finish]");
  if (!button) return;
  finishingTrip = tripsCache.find((trip) => String(trip.id) === button.dataset.finish);
  $("finish-form").reset();
  $("finish-defect-label").hidden = true;
  $("finish-title").textContent = `Принять ${finishingTrip.vehicle_plate} (поездка №${finishingTrip.id})`;
  const start = finishingTrip.odometer_start;
  $("finish-odometer").min = start ?? 0;
  $("finish-odometer-hint").textContent = start === null ? "" : `При выезде было ${start} км`;
  $("finish-dialog").showModal();
});

$("finish-has-defect").addEventListener("change", (event) => {
  $("finish-defect-label").hidden = !event.target.checked;
});

$("finish-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  const defect = $("finish-has-defect").checked ? (form.get("defect") || "").trim() : null;
  if ($("finish-has-defect").checked && !defect) return showMessage("Опишите неисправность");
  try {
    await api("POST", `trips/trips/${finishingTrip.id}/finish`, {
      odometer_km: Number(String(form.get("odometer_km")).replace(",", ".")),
      at: timeOrNull(form.get("at")),
      defect,
    });
    $("finish-dialog").close();
    showMessage(defect ? "Машина принята и отправлена в ремонт: выпускать её нельзя, пока механик не закончит"
      : "Машина принята и снова свободна", true);
    await loadTrips();
  } catch (error) {
    showMessage(error.message);
  }
});

// Путевой лист: печатная форма по данным поездки
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-waybill]");
  if (!button) return;
  const trip = tripsCache.find((item) => String(item.id) === button.dataset.waybill);
  const row = (name, value) => `<tr><th>${name}</th><td>${escapeHtml(value ?? "")}</td></tr>`;
  const page = window.open("", "_blank");
  page.document.write(`<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <title>Путевой лист № ${trip.id}</title>
    <style>body{font-family:Arial,sans-serif;margin:32px;font-size:14px}table{border-collapse:collapse;width:100%}
    th,td{border:1px solid #999;padding:6px 8px;text-align:left;vertical-align:top}th{width:40%;background:#f3f3f3}
    .sign{margin-top:40px;display:grid;grid-template-columns:1fr 1fr;gap:24px}</style></head><body>
    <h2>Путевой лист № ${trip.id}</h2>
    <table>
      ${row("Машина", trip.vehicle_plate)}
      ${row("Водитель", trip.driver_name)}
      ${trip.co_driver_name ? row("Второй водитель", trip.co_driver_name) : ""}
      ${row("Вид поездки", MODE_NAMES[trip.mode] || "обычная")}
      ${row("Задание", trip.purpose)}
      ${row("Выезд", formatTime(trip.started_at))}
      ${row("Плановое возвращение", formatTime(trip.planned_end))}
      ${row("Фактическое возвращение", formatTime(trip.finished_at))}
      ${row("Одометр при выезде, км", trip.odometer_start)}
      ${row("Одометр при возвращении, км", trip.odometer_end)}
      ${row("Пробег, км", trip.distance_km)}
      ${row("Предрейсовый медосмотр провёл", trip.medic)}
      ${row("Предрейсовый техосмотр провёл", trip.inspector)}
      ${row("Замечания водителя", trip.status === "finished" ? (trip.defect || "нет") : "")}
      ${row("Выпустил", who(trip.created_by))}
      ${row("Принял", trip.finished_by ? who(trip.finished_by) : "")}
    </table>
    <div class="sign"><div>Водитель ____________</div><div>Диспетчер ____________</div>
    <div>Медработник ____________</div><div>Контролёр ТС ____________</div></div>
    <script>window.print()<\/script></body></html>`);
  page.document.close();
});

// ---------- Обслуживание ----------

const ORDER_STATES = {
  waiting: badge("ждёт механика", "bad"),
  in_progress: badge("в работе", "warn"),
  done: badge("выполнено", "ok"),
};
const ORDER_KINDS = { repair: "ремонт", to: "плановое ТО" };

async function loadOrders() {
  const [orders, hours] = await Promise.all([
    api("GET", "maintenance/orders" + queryString({
      status: $("order-filter-status").value, kind: $("order-filter-kind").value,
    })),
    api("GET", "maintenance/working-hours"),
  ]);
  $("working-hours").textContent =
    `Сервис работает: ${hours.days}, ${hours.from}–${hours.to}. Сейчас ${hours.open_now ? "открыт" : "закрыт"}.`;

  const isMechanic = session.role === "mechanic";
  if (isMechanic) {
    vehicles = await api("GET", "fleet/vehicles");
    fillSelect("order-vehicle", vehicles.filter((v) => v.active), vehicleLabel, "Машина…");
  }
  fillTable("orders-body", orders.map((order) => {
    let action = "";
    if (isMechanic && order.status === "waiting") action = `<button class="small" data-order="${order.id}" data-action="start">Начать</button>`;
    if (isMechanic && order.status === "in_progress") action = `<button class="small" data-order="${order.id}" data-action="finish">Завершить</button>`;
    const kind = order.kind === "repair" ? badge("ремонт", "bad") : badge("плановое ТО", "warn");
    const source = order.created_by ? `открыл ${escapeHtml(who(order.created_by))}` : (order.trip_id ? `после поездки №${order.trip_id}` : "автоматически");
    const blocking = order.blocking && order.status !== "done" ? `<div class="sub">машина не выезжает</div>` : "";
    return `<tr><td>${order.id}</td><td>${escapeHtml(order.vehicle_plate)}</td>
            <td>${kind}<div>${escapeHtml(order.reason || "")}</div><div class="sub">${source}</div></td>
            <td>${ORDER_STATES[order.status]}${blocking}</td>
            <td>${formatTime(order.created_at)}</td><td>${formatTime(order.started_at)}</td>
            <td>${formatTime(order.finished_at)}</td>
            <td>${escapeHtml(order.mechanic ? who(order.mechanic) : "-")} / ${escapeHtml(order.finished_by ? who(order.finished_by) : "-")}</td><td>${action}</td></tr>`;
  }), 9);
}

$("order-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  try {
    const order = await api("POST", "maintenance/orders", {
      vehicle_id: Number(form.get("vehicle_id")), kind: form.get("kind"), reason: form.get("reason"),
    });
    event.target.reset();
    showMessage(`Заявка №${order.id} (${ORDER_KINDS[order.kind]}) открыта`, true);
    await loadOrders();
  } catch (error) {
    showMessage(error.message);
  }
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-order]");
  if (!button) return;
  try {
    await api("POST", `maintenance/orders/${button.dataset.order}/${button.dataset.action}`,
      { at: timeOrNull($("order-at").value) });
    showMessage(button.dataset.action === "start" ? "Обслуживание начато" : "Обслуживание завершено, машина допущена к работе", true);
    await loadOrders();
  } catch (error) {
    showMessage(error.message);
  }
});

// ---------- Журнал ----------

async function loadJournal() {
  const entries = await api("GET", "reports/journal" + queryString({
    from: $("journal-from").value, to: $("journal-to").value,
    kind: $("journal-kind").value, booking_id: $("journal-booking").value,
  }));
  fillTable("journal-body", entries.map((entry) =>
    `<tr><td>${formatTime(entry.at)}${lateEntry(entry)}</td><td>${escapeHtml(who(entry.by))}</td><td>${escapeHtml(entry.text)}</td></tr>`), 3);
}

// Если событие внесли сильно позже, чем оно произошло, это видно в журнале
function lateEntry(entry) {
  if (!entry.recorded_at) return "";
  const gap = Math.abs(new Date(entry.recorded_at) - new Date(entry.at)) / 60000;
  return gap > 10 ? `<div class="sub">внесено ${formatTime(entry.recorded_at)}</div>` : "";
}

// ---------- Отчёты ----------

$("report-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  const query = `from=${form.get("from")}&to=${form.get("to")}`;
  try {
    const [byVehicles, byDrivers] = await Promise.all([
      api("GET", "reports/vehicles?" + query), api("GET", "reports/drivers?" + query),
    ]);
    fillTable("report-vehicles-body", byVehicles.rows.map((row) =>
      `<tr><td>${escapeHtml(row.vehicle_plate)}</td><td>${row.trips_count}</td><td>${row.distance_km}</td>
       <td>${row.hours_on_trips}</td><td>${row.hours_waiting_service}</td><td>${row.hours_in_service}</td>
       <td>${row.utilization_percent}</td><td>${row.work_utilization_percent ?? "-"}</td></tr>`), 8);
    fillTable("report-drivers-body", byDrivers.rows.map((row) => {
      const days = Object.entries(row.hours_by_day)
        .map(([day, hours]) => `${day.slice(8)}.${day.slice(5, 7)}: ${hours} ч`).join("<br>");
      return `<tr><td>${escapeHtml(row.driver_name)}</td><td>${row.trips_count}</td>
              <td>${row.hours_worked}</td><td>${row.distance_km}</td><td>${days}</td></tr>`;
    }), 5);
  } catch (error) {
    showMessage(error.message);
  }
});

// ---------- Запуск ----------

if (session) showApp();
