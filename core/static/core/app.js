document.addEventListener("DOMContentLoaded", () => {
    // 1. Синхронизация aria-expanded и позиционирование popover-меню при отсутствии CSS Anchor Positioning
    const supportsAnchor = typeof CSS !== "undefined" && CSS.supports("position-area: block-end");
    const supportsInvoker = "commandForElement" in HTMLButtonElement.prototype;

    function positionPopoverFallback(trigger, popoverEl) {
        if (supportsAnchor || !trigger) return;
        const rect = trigger.getBoundingClientRect();
        const menuWidth = popoverEl.offsetWidth || 200;
        const menuHeight = popoverEl.offsetHeight || 120;
        let left = rect.right - menuWidth;
        if (left < 8) left = Math.max(8, rect.left);
        if (left + menuWidth > window.innerWidth - 8) {
            left = Math.max(8, window.innerWidth - menuWidth - 8);
        }
        let top = rect.bottom + 6;
        if (top + menuHeight > window.innerHeight - 8) {
            top = Math.max(8, rect.top - menuHeight - 6);
        }
        popoverEl.style.left = `${left}px`;
        popoverEl.style.top = `${top}px`;
    }

    document.querySelectorAll(".popup-menu[popover]").forEach((popoverEl) => {
        const trigger = document.querySelector(`[commandfor="${popoverEl.id}"]`);
        popoverEl.addEventListener("toggle", (event) => {
            const isOpen = event.newState === "open";
            if (trigger) {
                trigger.setAttribute("aria-expanded", String(isOpen));
            }
            if (isOpen) {
                positionPopoverFallback(trigger, popoverEl);
            }
        });
    });

    // 2. Fallback для браузеров без нативных Invoker Commands (commandfor / command)
    if (!supportsInvoker) {
        document.addEventListener("click", (event) => {
            const button = event.target.closest("button[commandfor][command]");
            if (!button) return;
            const target = document.getElementById(button.getAttribute("commandfor"));
            if (!target) return;
            const command = button.getAttribute("command");
            if (command === "toggle-popover" && typeof target.togglePopover === "function") {
                target.togglePopover();
            } else if (command === "show-modal" && typeof target.showModal === "function") {
                target.showModal();
            } else if (command === "close" && typeof target.close === "function") {
                target.close();
            }
        });
    }

    // 3. Fallback для клавиатурной навигации в [focusgroup~="menu"]
    if (!("focusGroup" in HTMLElement.prototype)) {
        document.querySelectorAll('[focusgroup~="menu"]').forEach((group) => {
            group.setAttribute("role", "menu");
            const items = () =>
                Array.from(group.querySelectorAll("a, button")).filter(
                    (el) => !el.disabled && el.offsetParent !== null
                );

            items().forEach((item) => {
                if (!item.hasAttribute("role")) {
                    item.setAttribute("role", "menuitem");
                }
            });

            group.addEventListener("keydown", (event) => {
                if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
                const list = items();
                if (!list.length) return;
                event.preventDefault();
                const currentIdx = list.indexOf(document.activeElement);
                let nextIdx = 0;
                if (event.key === "ArrowDown") {
                    nextIdx = currentIdx < 0 ? 0 : (currentIdx + 1) % list.length;
                } else if (event.key === "ArrowUp") {
                    nextIdx = currentIdx <= 0 ? list.length - 1 : currentIdx - 1;
                } else if (event.key === "End") {
                    nextIdx = list.length - 1;
                }
                list[nextIdx].focus();
            });
        });
    }

    // 4. Модальное окно подтверждения удаления (<dialog>)
    const confirmDialog = document.getElementById("confirm-delete-dialog");
    if (confirmDialog) {
        const titleEl = document.getElementById("confirm-delete-title");
        const descEl = document.getElementById("confirm-delete-desc");
        const formEl = document.getElementById("confirm-delete-form");

        document.addEventListener("click", (event) => {
            const trigger = event.target.closest("[data-delete-url]");
            if (!trigger) return;

            // Закрываем открытый popover, если кнопка была внутри меню карточки
            const parentPopover = trigger.closest("[popover]");
            if (parentPopover && typeof parentPopover.hidePopover === "function") {
                try {
                    parentPopover.hidePopover();
                } catch (_) {
                    // игнорируем, если уже закрыт
                }
            }

            const targetUrl = trigger.getAttribute("data-delete-url");
            const targetTitle = trigger.getAttribute("data-delete-title") || "Удалить элемент?";
            const targetDesc =
                trigger.getAttribute("data-delete-desc") ||
                "Это действие нельзя отменить.";

            if (titleEl) titleEl.textContent = targetTitle;
            if (descEl) descEl.textContent = targetDesc;
            if (formEl && targetUrl) formEl.setAttribute("action", targetUrl);

            confirmDialog.showModal();
        });

        // Fallback для light-dismiss (closedby="any")
        if (!("closedBy" in HTMLDialogElement.prototype)) {
            const isOutside = (e) => {
                const r = confirmDialog.getBoundingClientRect();
                return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
            };
            let pressedOutside = false;
            confirmDialog.addEventListener("pointerdown", (e) => {
                pressedOutside = isOutside(e);
            });
            confirmDialog.addEventListener("pointerup", (e) => {
                if (pressedOutside && isOutside(e)) confirmDialog.close();
            });
        }
    }

    // 5. Индикатор выбранных файлов для кастомного file-picker
    document.querySelectorAll('input[type="file"][data-file-status]').forEach((input) => {
        const statusEl = document.getElementById(input.getAttribute("data-file-status"));
        if (!statusEl) return;
        input.addEventListener("change", () => {
            if (!input.files || input.files.length === 0) {
                statusEl.textContent = "Файл пока не выбран";
            } else if (input.files.length === 1) {
                statusEl.textContent = input.files[0].name;
            } else {
                statusEl.textContent = `Выбрано файлов: ${input.files.length}`;
            }
        });
    });

    // 6. Поиск и выбор учебной группы (ARIA-combobox поверх <select>)
    const LATIN_TO_CYRILLIC = {
        a: "а",
        c: "с",
        e: "е",
        h: "н",
        k: "к",
        m: "м",
        o: "о",
        p: "р",
        t: "т",
        x: "х",
        y: "у",
    };

    const normalizeSearch = (value) =>
        String(value || "")
            .toLocaleLowerCase("ru")
            .replace(/[acehkmoptxy]/g, (ch) => LATIN_TO_CYRILLIC[ch] || ch);

    const compactGroupCode = (value) => normalizeSearch(value).replace(/[\s\-–—]+/g, "");

    const buildHighlightedName = (label, labelNorm, tokens) => {
        const span = document.createElement("span");
        span.className = "group-option-name";
        if (!tokens.length || label.length !== labelNorm.length) {
            span.textContent = label;
            return span;
        }

        let matchStart = -1;
        let matchLen = 0;
        for (const token of tokens) {
            if (!token) continue;
            const idx = labelNorm.indexOf(token);
            if (idx !== -1 && (matchStart === -1 || idx < matchStart)) {
                matchStart = idx;
                matchLen = token.length;
            }
        }

        if (matchStart === -1 || matchLen === 0) {
            span.textContent = label;
            return span;
        }

        if (matchStart > 0) {
            span.appendChild(document.createTextNode(label.slice(0, matchStart)));
        }
        const mark = document.createElement("mark");
        mark.className = "group-option-match";
        mark.textContent = label.slice(matchStart, matchStart + matchLen);
        span.appendChild(mark);
        if (matchStart + matchLen < label.length) {
            span.appendChild(document.createTextNode(label.slice(matchStart + matchLen)));
        }
        return span;
    };

    const createSvgIcon = (pathD, size = 16) => {
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.setAttribute("width", String(size));
        svg.setAttribute("height", String(size));
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("fill", "none");
        svg.setAttribute("aria-hidden", "true");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", pathD);
        path.setAttribute("stroke", "currentColor");
        path.setAttribute("stroke-width", "1.9");
        path.setAttribute("stroke-linecap", "round");
        path.setAttribute("stroke-linejoin", "round");
        svg.appendChild(path);
        return svg;
    };

    const MAX_RENDERED_GROUPS = 100;

    document.querySelectorAll("[data-group-combobox]").forEach((container, idx) => {
        const select = container.querySelector("select");
        if (!select) return;

        const items = Array.from(select.options)
            .filter((opt) => opt.value !== "")
            .map((opt) => {
                const label = opt.textContent.trim();
                const meta = (opt.getAttribute("data-meta") || "").trim();
                const level = (opt.getAttribute("data-level") || "").trim();
                const nameNorm = normalizeSearch(label);
                const nameCompact = compactGroupCode(label);
                const fullSearch = normalizeSearch(`${label} ${nameCompact} ${meta} ${level}`);
                return {
                    value: opt.value,
                    label,
                    meta,
                    nameNorm,
                    nameCompact,
                    fullSearch,
                };
            });

        if (items.length === 0) return;

        const byValue = new Map(items.map((item) => [item.value, item]));
        const originalId = select.id || `group-combobox-${idx}`;
        const listboxId = `${originalId}-listbox`;
        const feedbackId = `${originalId}-client-error`;
        const serverErrorId = container.getAttribute("data-error-id") || "";
        const placeholder = container.getAttribute("data-placeholder") || "Поиск учебной группы...";
        const wasRequired = select.required;
        const hasServerError = select.classList.contains("is-invalid");

        select.id = `${originalId}-native`;
        select.required = false;
        select.tabIndex = -1;
        select.setAttribute("aria-hidden", "true");
        select.classList.add("group-combobox-native");
        container.classList.add("is-enhanced");

        const controlWrap = document.createElement("div");
        controlWrap.className = "group-combobox-control";

        const iconWrap = document.createElement("span");
        iconWrap.className = "group-combobox-icon";
        iconWrap.setAttribute("aria-hidden", "true");
        iconWrap.appendChild(
            createSvgIcon("M21 21l-4.35-4.35M10.5 18a7.5 7.5 0 1 1 0-15 7.5 7.5 0 0 1 0 15z", 16)
        );

        const input = document.createElement("input");
        input.type = "text";
        input.id = originalId;
        input.className = "control group-combobox-input";
        input.placeholder = placeholder;
        input.autocomplete = "off";
        input.spellcheck = false;
        input.required = wasRequired;
        input.setAttribute("role", "combobox");
        input.setAttribute("aria-autocomplete", "list");
        input.setAttribute("aria-expanded", "false");
        input.setAttribute("aria-controls", listboxId);
        if (hasServerError) {
            input.classList.add("is-invalid");
            input.setAttribute("aria-invalid", "true");
        }

        const actionsWrap = document.createElement("div");
        actionsWrap.className = "group-combobox-actions";

        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.className = "group-combobox-clear";
        clearBtn.setAttribute("aria-label", "Очистить выбранную группу");
        clearBtn.tabIndex = -1;
        clearBtn.appendChild(createSvgIcon("M18 6L6 18M6 6l12 12", 15));

        const toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "group-combobox-toggle";
        toggleBtn.setAttribute("aria-label", "Показать список групп");
        toggleBtn.setAttribute("aria-expanded", "false");
        toggleBtn.tabIndex = -1;
        toggleBtn.appendChild(createSvgIcon("M6 9l6 6 6-6", 16));

        const menu = document.createElement("ul");
        menu.id = listboxId;
        menu.className = "group-combobox-menu";
        menu.setAttribute("role", "listbox");
        menu.hidden = true;

        const feedbackEl = document.createElement("div");
        feedbackEl.id = feedbackId;
        feedbackEl.className = "group-combobox-feedback";
        feedbackEl.hidden = true;

        const statusEl = document.createElement("span");
        statusEl.className = "visually-hidden";
        statusEl.setAttribute("role", "status");
        statusEl.setAttribute("aria-live", "polite");
        statusEl.setAttribute("aria-atomic", "true");

        actionsWrap.append(clearBtn, toggleBtn);
        controlWrap.append(iconWrap, input, actionsWrap);
        container.append(controlWrap, menu, feedbackEl, statusEl);

        let selectedItem = select.value ? byValue.get(select.value) || null : null;
        if (selectedItem) {
            input.value = selectedItem.label;
        }
        const syncClearVisibility = () => {
            const hasValue = input.value.length > 0;
            clearBtn.hidden = !hasValue;
            controlWrap.classList.toggle("has-value", hasValue);
        };
        syncClearVisibility();

        let isOpen = false;
        let userTypedSinceFocus = false;
        let renderedItems = [];
        let activeIndex = -1;
        let liveTimer = null;

        const syncDescribedBy = () => {
            const ids = [];
            if (serverErrorId && document.getElementById(serverErrorId)) ids.push(serverErrorId);
            if (!feedbackEl.hidden) ids.push(feedbackId);
            if (ids.length) {
                input.setAttribute("aria-describedby", ids.join(" "));
            } else {
                input.removeAttribute("aria-describedby");
            }
        };
        syncDescribedBy();

        const setClientError = (message) => {
            if (message) {
                feedbackEl.textContent = message;
                feedbackEl.hidden = false;
                input.classList.add("is-invalid");
                input.setAttribute("aria-invalid", "true");
            } else {
                feedbackEl.textContent = "";
                feedbackEl.hidden = true;
                input.classList.toggle("is-invalid", hasServerError);
                if (!hasServerError) {
                    input.removeAttribute("aria-invalid");
                }
            }
            syncDescribedBy();
        };

        const announceStatus = (text) => {
            if (liveTimer) window.clearTimeout(liveTimer);
            liveTimer = window.setTimeout(() => {
                statusEl.textContent = text;
            }, 250);
        };

        const findExactMatch = (rawText) => {
            const compact = compactGroupCode(rawText.trim());
            if (!compact) return null;
            return items.find((item) => item.nameCompact === compact) || null;
        };

        const filterItems = (rawText, showAll = false) => {
            const cleaned = rawText.trim();
            if (showAll || !cleaned) {
                if (selectedItem && items.indexOf(selectedItem) >= MAX_RENDERED_GROUPS) {
                    const withoutSelected = items.filter((item) => item !== selectedItem);
                    return {
                        matches: [selectedItem, ...withoutSelected],
                        totalCount: items.length,
                        tokens: [],
                    };
                }
                return { matches: items, totalCount: items.length, tokens: [] };
            }

            const normalized = normalizeSearch(cleaned);
            const tokens = normalized.split(/\s+/).filter(Boolean);
            const compactQuery = compactGroupCode(cleaned);

            const scored = [];
            for (const item of items) {
                if (!tokens.every((token) => item.fullSearch.includes(token))) {
                    continue;
                }
                let score = 3;
                if (compactQuery && item.nameCompact.startsWith(compactQuery)) {
                    score = 0;
                } else if (compactQuery && item.nameCompact.includes(compactQuery)) {
                    score = 1;
                } else if (tokens.every((token) => item.nameNorm.includes(token))) {
                    score = 2;
                }
                scored.push({ item, score });
            }

            scored.sort((a, b) => a.score - b.score);
            return {
                matches: scored.map((entry) => entry.item),
                totalCount: scored.length,
                tokens,
            };
        };

        const repositionMenu = () => {
            if (!isOpen) return;
            const rect = controlWrap.getBoundingClientRect();
            const spaceBelow = window.innerHeight - rect.bottom - 12;
            const spaceAbove = rect.top - 12;
            const flipUp = spaceBelow < 220 && spaceAbove > spaceBelow;
            menu.classList.toggle("is-flipped-up", flipUp);
            const available = flipUp ? spaceAbove : spaceBelow;
            menu.style.maxHeight = `${Math.max(150, Math.min(300, available))}px`;
        };

        const updateActiveOption = () => {
            const optionEls = menu.querySelectorAll(".group-combobox-option");
            optionEls.forEach((el, i) => {
                const active = i === activeIndex;
                el.classList.toggle("is-active", active);
                if (active) {
                    input.setAttribute("aria-activedescendant", el.id);
                    el.scrollIntoView({ block: "nearest" });
                }
            });
            if (activeIndex < 0 || !optionEls[activeIndex]) {
                input.removeAttribute("aria-activedescendant");
            }
        };

        const renderMenu = ({ showAll = false } = {}) => {
            const { matches, totalCount, tokens } = filterItems(input.value, showAll);
            const visible = matches.slice(0, MAX_RENDERED_GROUPS);
            renderedItems = visible;

            const selectedIdx = selectedItem ? visible.indexOf(selectedItem) : -1;
            activeIndex = selectedIdx !== -1 ? selectedIdx : visible.length > 0 ? 0 : -1;

            const fragment = document.createDocumentFragment();

            if (visible.length === 0) {
                const emptyLi = document.createElement("li");
                emptyLi.className = "group-combobox-empty";
                emptyLi.textContent =
                    "Группа не найдена. Введите номер полностью или часть кода, например М3О-236БВ-25.";
                fragment.appendChild(emptyLi);
                menu.replaceChildren(fragment);
                input.removeAttribute("aria-activedescendant");
                announceStatus("Совпадений не найдено");
                return;
            }

            if (totalCount > MAX_RENDERED_GROUPS) {
                const hintLi = document.createElement("li");
                hintLi.className = "group-combobox-hint";
                hintLi.setAttribute("role", "presentation");
                hintLi.textContent = `Показаны первые ${MAX_RENDERED_GROUPS} из ${totalCount} групп — начните ввод для быстрого поиска`;
                fragment.appendChild(hintLi);
            }

            visible.forEach((item, i) => {
                const li = document.createElement("li");
                li.id = `${originalId}-opt-${i}`;
                li.className = "group-combobox-option";
                li.setAttribute("role", "option");
                const isSelected = selectedItem === item;
                li.setAttribute("aria-selected", isSelected ? "true" : "false");

                const nameEl = buildHighlightedName(item.label, item.nameNorm, tokens);
                li.appendChild(nameEl);

                if (item.meta || isSelected) {
                    const right = document.createElement("span");
                    right.className = "group-option-right";
                    if (item.meta) {
                        const metaEl = document.createElement("span");
                        metaEl.className = "group-option-meta";
                        metaEl.textContent = item.meta;
                        right.appendChild(metaEl);
                    }
                    if (isSelected) {
                        const checkEl = document.createElement("span");
                        checkEl.className = "group-option-check";
                        checkEl.appendChild(createSvgIcon("M5 13l4 4L19 7", 15));
                        right.appendChild(checkEl);
                    }
                    li.appendChild(right);
                }

                li.addEventListener("pointerdown", (event) => {
                    event.preventDefault();
                });
                li.addEventListener("click", () => {
                    selectItem(item);
                });
                li.addEventListener("pointerenter", () => {
                    activeIndex = i;
                    updateActiveOption();
                });

                fragment.appendChild(li);
            });

            menu.replaceChildren(fragment);
            updateActiveOption();

            if (!showAll && input.value.trim()) {
                announceStatus(`Найдено групп: ${totalCount}`);
            }
        };

        const openMenu = ({ showAll = false } = {}) => {
            isOpen = true;
            menu.hidden = false;
            input.setAttribute("aria-expanded", "true");
            toggleBtn.setAttribute("aria-expanded", "true");
            renderMenu({ showAll });
            repositionMenu();
        };

        const closeMenu = () => {
            if (!isOpen) return;
            isOpen = false;
            menu.hidden = true;
            input.setAttribute("aria-expanded", "false");
            toggleBtn.setAttribute("aria-expanded", "false");
            input.removeAttribute("aria-activedescendant");
        };

        const selectItem = (item) => {
            selectedItem = item;
            select.value = item.value;
            input.value = item.label;
            syncClearVisibility();
            userTypedSinceFocus = false;
            input.setCustomValidity("");
            setClientError("");
            select.dispatchEvent(new Event("change", { bubbles: true }));
            closeMenu();
        };

        input.addEventListener("focus", () => {
            userTypedSinceFocus = false;
            if (!isOpen) {
                openMenu({ showAll: true });
            }
        });

        input.addEventListener("click", () => {
            if (!isOpen) {
                openMenu({ showAll: !userTypedSinceFocus });
            }
        });

        input.addEventListener("input", () => {
            userTypedSinceFocus = true;
            input.setCustomValidity("");
            setClientError("");

            const trimmed = input.value.trim();
            if (!selectedItem || trimmed !== selectedItem.label) {
                selectedItem = null;
                select.value = "";
            }
            syncClearVisibility();
            openMenu({ showAll: false });
        });

        input.addEventListener("keydown", (event) => {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                if (!isOpen) {
                    openMenu({ showAll: !userTypedSinceFocus });
                } else if (renderedItems.length > 0) {
                    activeIndex = Math.min(renderedItems.length - 1, activeIndex + 1);
                    updateActiveOption();
                }
            } else if (event.key === "ArrowUp") {
                event.preventDefault();
                if (!isOpen) {
                    openMenu({ showAll: !userTypedSinceFocus });
                } else if (renderedItems.length > 0) {
                    activeIndex = Math.max(0, activeIndex - 1);
                    updateActiveOption();
                }
            } else if (event.key === "Enter") {
                if (isOpen) {
                    event.preventDefault();
                    if (activeIndex >= 0 && renderedItems[activeIndex]) {
                        selectItem(renderedItems[activeIndex]);
                    } else {
                        const exact = findExactMatch(input.value);
                        if (exact) selectItem(exact);
                    }
                } else if (!select.value && input.value.trim()) {
                    const exact = findExactMatch(input.value);
                    if (exact) selectItem(exact);
                }
            } else if (event.key === "Escape") {
                if (isOpen) {
                    event.preventDefault();
                    event.stopPropagation();
                    closeMenu();
                }
            }
        });

        clearBtn.addEventListener("pointerdown", (event) => {
            event.preventDefault();
        });
        clearBtn.addEventListener("click", () => {
            selectedItem = null;
            select.value = "";
            input.value = "";
            syncClearVisibility();
            userTypedSinceFocus = true;
            input.setCustomValidity("");
            setClientError("");
            input.focus();
            openMenu({ showAll: true });
        });

        toggleBtn.addEventListener("pointerdown", (event) => {
            event.preventDefault();
        });
        toggleBtn.addEventListener("click", () => {
            if (isOpen) {
                closeMenu();
            } else {
                input.focus();
                openMenu({ showAll: !userTypedSinceFocus });
            }
        });

        container.addEventListener("focusout", (event) => {
            if (event.relatedTarget && container.contains(event.relatedTarget)) {
                return;
            }
            window.requestAnimationFrame(() => {
                if (container.contains(document.activeElement)) return;
                closeMenu();
                const trimmed = input.value.trim();
                if (!select.value && trimmed) {
                    const exact = findExactMatch(trimmed);
                    if (exact) {
                        selectItem(exact);
                    } else {
                        setClientError("Выберите группу из выпадающего списка.");
                    }
                }
            });
        });

        document.addEventListener("pointerdown", (event) => {
            if (isOpen && !container.contains(event.target)) {
                closeMenu();
            }
        });

        window.addEventListener("resize", repositionMenu, { passive: true });
        window.addEventListener("scroll", repositionMenu, { passive: true });

        const parentForm = select.form;
        if (parentForm) {
            parentForm.addEventListener("submit", (event) => {
                const trimmed = input.value.trim();
                if (!select.value && trimmed) {
                    const exact = findExactMatch(trimmed);
                    if (exact) {
                        selectItem(exact);
                        return;
                    }
                }
                if (wasRequired && !select.value) {
                    event.preventDefault();
                    if (!trimmed) {
                        input.setCustomValidity("Выберите учебную группу из списка.");
                    } else {
                        input.setCustomValidity("Выберите существующую группу из списка.");
                        setClientError("Выберите существующую группу из списка.");
                        openMenu({ showAll: false });
                    }
                    input.reportValidity();
                }
            });
        }
    });

    const creditForms = document.querySelectorAll("[data-credit-form]");
    if (creditForms.length > 0 && typeof window.fetch === "function") {
        const liveStatus = document.createElement("div");
        liveStatus.id = "credit-live-status";
        liveStatus.className = "visually-hidden";
        liveStatus.setAttribute("role", "status");
        liveStatus.setAttribute("aria-live", "polite");
        document.body.appendChild(liveStatus);

        creditForms.forEach((form) => {
            form.addEventListener("submit", async (event) => {
                event.preventDefault();
                const btn = form.querySelector("[data-credit-btn]");
                const card = form.closest(".lesson-card");
                const badgesWrap = card ? card.querySelector(".lesson-badges") : null;
                if (!btn || btn.disabled) return;

                btn.disabled = true;
                btn.setAttribute("aria-busy", "true");

                try {
                    const response = await fetch(form.action, {
                        method: "POST",
                        body: new FormData(form),
                        headers: {
                            "X-Requested-With": "XMLHttpRequest",
                        },
                        credentials: "same-origin",
                    });
                    const data = await response.json().catch(() => null);
                    if (!response.ok || !data || !data.ok) {
                        const errMsg = (data && data.error) || "Не удалось обновить отметку зачёта.";
                        liveStatus.textContent = errMsg;
                        HTMLFormElement.prototype.submit.call(form);
                        return;
                    }

                    const marked = Boolean(data.marked);
                    if (card) {
                        card.classList.toggle("lesson-card-marked", marked);
                    }
                    btn.classList.toggle("is-active", marked);
                    btn.setAttribute("aria-pressed", String(marked));
                    btn.textContent = marked ? "Зачёт ✓ · Снять" : "Отметить как зачёт";

                    if (badgesWrap) {
                        const existingBadge = badgesWrap.querySelector("[data-credit-badge]");
                        if (marked && !existingBadge) {
                            const badge = document.createElement("span");
                            badge.className = "badge badge-credit";
                            badge.setAttribute("data-credit-badge", "");
                            badge.textContent = "Зачёт";
                            badgesWrap.appendChild(badge);
                        } else if (!marked && existingBadge) {
                            existingBadge.remove();
                        }
                    }

                    liveStatus.textContent = data.message || (marked ? "Отмечено как зачёт" : "Отметка снята");
                } catch (_err) {
                    HTMLFormElement.prototype.submit.call(form);
                } finally {
                    btn.disabled = false;
                    btn.removeAttribute("aria-busy");
                }
            });
        });
    }

    document.querySelectorAll("[data-copy-text]").forEach((btn) => {
        btn.addEventListener("click", async () => {
            const text = btn.getAttribute("data-copy-text") || "";
            if (!text) return;
            const prev = btn.textContent;
            try {
                if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
                    await navigator.clipboard.writeText(text);
                } else {
                    const ta = document.createElement("textarea");
                    ta.value = text;
                    ta.setAttribute("readonly", "");
                    ta.style.position = "fixed";
                    ta.style.opacity = "0";
                    document.body.appendChild(ta);
                    ta.select();
                    document.execCommand("copy");
                    ta.remove();
                }
                btn.textContent = "Скопировано";
                window.setTimeout(() => {
                    btn.textContent = prev;
                }, 1800);
            } catch (_err) {
                btn.textContent = "Скопируйте вручную";
                window.setTimeout(() => {
                    btn.textContent = prev;
                }, 2200);
            }
        });
    });
});
