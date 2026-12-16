// Scripts to improve search functionality
// Partially adapted from Princeton-CDH/geniza project https://github.com/Princeton-CDH/geniza/

let textInput;
let sortElement;
let displayElement;
let relevanceSortOption;
let defaultSortOption;
let form;
let startYearSelect;
let endYearSelect;
let hideUndatedCheckbox;
let resetDateRangeButton;
let resetFiltersButton;
let allFilters;
let urlParams;
let queryMinYear;
let queryMaxYear;
let authorsFilter;
let authorsMultiselect;

window.addEventListener("DOMContentLoaded", () => {
    // Get URL params
    if (window.location.search) {
        urlParams = new URLSearchParams(window.location.search);
        queryMinYear = urlParams.get('start_date');
        queryMaxYear = urlParams.get('end_date');
    }

    // initialize elements
    form = document.querySelector("form#search-form");
    startYearSelect = document.getElementById("id_start_year");
    endYearSelect = document.getElementById("id_end_year");
    hideUndatedCheckbox = document.getElementById("id_hide_undated");
    resetDateRangeButton = document.getElementById("reset-date-range");
    sortElement = document.querySelector("select#id_sort");
    displayElement = document.querySelector("select#id_display");
    relevanceSortOption = sortElement.querySelector("option[value='_score']");
    defaultSortOption = sortElement.querySelector("option[value='label_alphabetical']");
    textInput = document.querySelector("input[type='search']");
    // authorsFilter = document.querySelector("input[type='text']#authors-filter");
    authorsMultiselect = document.querySelector("select[name='author']");

    // Attach event listener to sort dropdown to auto-submit
    sortElement.addEventListener("change", handleSort);
    if (displayElement) {
        displayElement.addEventListener("change", () => form.submit());
    }

    // Attach event listeners to text input to update sort
    textInput.addEventListener("input", autoUpdateSort);
    if (textInput.value.trim() == "") {
        disableRelevanceSort();
    }

    // Attach event listener to filter author multiselect options
    // authorsFilter.addEventListener("input", handleAuthorsFilter);

    // Set up start/end year dropdowns
    setUpYearDropdowns();

    // "Hide volumes without a published date" is unchecked by default and its
    // checked state is rendered server-side (see hide_undated_checked), so
    // there's no need to set it here.

    // Reset button is absent alongside the year selects when nothing is dated.
    if (resetDateRangeButton) {
        resetDateRangeButton.addEventListener("click", resetDateRange);
    }

    // "Show them" link on the empty-results note: untick "hide undated" and search
    const showUndatedButton = document.getElementById("show-undated");
    if (showUndatedButton && hideUndatedCheckbox) {
        showUndatedButton.addEventListener("click", () => {
            hideUndatedCheckbox.checked = false;
            form.submit();
        });
    }

    // Add reset filters event listener
    allFilters = document.querySelectorAll("#search-filters select");
    document.querySelectorAll("button.reset-filters").forEach(button => {
        button.addEventListener("click", resetFilters);
    });

    setUpActiveFilters();
    setUpFiltersModal();
});

function setUpFiltersModal() {
    // In the "Applied filters" modal, selecting a chip's X queues its removal instead
    // of reloading the page, so several can be removed in one go. "Apply" then
    // reloads the search without them; closing the modal any other way discards
    // the queue. Without JS each X stays a plain link that removes one filter.
    const modal = document.getElementById("modal-filters");
    const applyButton = document.getElementById("apply-filter-removal");
    const clearAll = document.getElementById("modal-clear-all");
    if (!modal || !applyButton) return;
    const chips = Array.from(modal.querySelectorAll(".rx-filter-chip[data-param]"));
    const removed = () => chips.filter((chip) => chip.classList.contains("is-removed"));

    const refresh = () => {
        const count = removed().length;
        // Apply only appears once there is something to apply
        applyButton.hidden = count === 0;
        applyButton.textContent = count ? `Apply (${count})` : "Apply";
    };
    const setRemoved = (chip, isRemoved) => {
        chip.classList.toggle("is-removed", isRemoved);
        const action = chip.querySelector(".rx-filter-chip__action");
        action.setAttribute("aria-pressed", isRemoved ? "true" : "false");
        action.title = isRemoved ? "Keep filter" : "Remove filter";
    };

    chips.forEach((chip) => {
        const action = chip.querySelector(".rx-filter-chip__action");
        action.setAttribute("role", "button");
        action.setAttribute("aria-pressed", "false");
        action.addEventListener("click", (event) => {
            event.preventDefault();
            setRemoved(chip, !chip.classList.contains("is-removed"));
            refresh();
        });
    });

    if (clearAll) {
        clearAll.addEventListener("click", (event) => {
            event.preventDefault();
            chips.forEach((chip) => setRemoved(chip, true));
            refresh();
        });
    }

    applyButton.addEventListener("click", () => {
        const params = new URLSearchParams(window.location.search);
        removed().forEach((chip) => {
            const { param, value } = chip.dataset;
            const kept = params.getAll(param).filter((v) => v !== value);
            params.delete(param);
            kept.forEach((v) => params.append(param, v));
            // relevance sort needs search terms
            if (param === "q" && params.get("sort") === "_score") params.delete("sort");
        });
        // the result set changes, so the old page number may no longer exist
        params.delete("page");
        const query = params.toString();
        window.location.href = window.location.pathname + (query ? `?${query}` : "");
    });

    modal.addEventListener("hidden", (event) => {
        if (event.target !== modal) return;
        chips.forEach((chip) => setRemoved(chip, false));
        refresh();
    });
}

function setUpActiveFilters() {
    // Keep the applied-filter chips to two lines. When they do not all fit, end
    // the second line with "… +N" (N = chips cut off), which opens a modal
    // listing every one. Without JS the chips are not clamped, so nothing is
    // ever hidden.
    const container = document.getElementById("active-filters");
    if (!container) return;
    const chips = container.querySelector(".rx-active-filters__chips");

    // "… +N" marker shown after the last visible chip when some are cut off
    const ellipsis = document.createElement("button");
    ellipsis.type = "button";
    ellipsis.className = "rx-filter-button rx-filter-more";
    ellipsis.addEventListener("click", () => UIkit.modal("#modal-filters").show());

    const update = () => {
        const filterChips = Array.from(chips.querySelectorAll(".rx-filter-chip"));
        filterChips.forEach((chip) => chip.classList.remove("is-overflow"));
        ellipsis.remove();
        container.classList.add("is-clamped");

        if (chips.scrollHeight <= chips.clientHeight + 1) return;

        // An element fits when it ends within the two clamped rows
        const limit = chips.getBoundingClientRect().top + chips.clientHeight + 1;
        const fits = (el) => el.getBoundingClientRect().bottom <= limit;
        const place = (count) => {
            filterChips.forEach((chip, i) => chip.classList.toggle("is-overflow", i >= count));
            chips.insertBefore(ellipsis, filterChips[count] || null);
            const hiddenCount = filterChips.length - count;
            ellipsis.textContent = `… +${hiddenCount}`;
            ellipsis.title = `Show all ${filterChips.length} filters`;
            ellipsis.setAttribute("aria-label", `Show all ${filterChips.length} filters (${hiddenCount} more)`);
        };

        let visible = filterChips.filter(fits).length;
        place(visible);
        // the "…" must not wrap onto a third row: give up chips until it fits
        while (visible > 0 && !fits(ellipsis)) {
            visible -= 1;
            place(visible);
        }
    };
    update();
    // chips rewrap when the window or the filter column layout changes
    window.addEventListener("resize", update);
}

function setUpYearDropdowns() {
    // Prepare the start/end year dropdowns based on available data.
    // Both dropdowns start on a blank "Any" option, which sends no date
    // filter at all. A year is only sent when the user actually picks one.

    // The year selects are omitted when the current result scope has no dated
    // volumes at all (template gates them on date_range_has_dated). Nothing to
    // wire up in that case.
    if (!startYearSelect || !endYearSelect) return;

    // Get min and max from data attributes set from Elasticsearch aggregations
    const container = document.getElementById("date-range-filter");
    const minDate = container.getAttribute("data-min-date");
    const maxDate = container.getAttribute("data-max-date");
    let minYear = minDate ? parseInt(minDate.split("-")[0]) : 0;
    let maxYear = maxDate ? parseInt(maxDate.split("-")[0]) : 0;

    // Years currently applied through the URL (null means "Any")
    const selectedStartYear = yearFromParam(queryMinYear);
    const selectedEndYear = yearFromParam(queryMaxYear);

    // A year from the URL must always exist as an option, even when the
    // current results span a narrower range, so the dropdown never shows
    // "Any" while the URL still filters by a year.
    [selectedStartYear, selectedEndYear].forEach((year) => {
        if (year === null) return;
        minYear = minYear ? Math.min(minYear, year) : year;
        maxYear = maxYear ? Math.max(maxYear, year) : year;
    });
    minYear = minYear || 1;
    maxYear = maxYear || new Date().getFullYear();

    // Volumes dated before year 1 CE get clamped to year 1 on the backend
    // (there's no way to represent BCE with a plain JS/Python date), so make
    // that clear on the option itself rather than silently showing "1".
    const hasBce = container.getAttribute("data-has-bce") === "true";
    const minYearLabel = hasBce && minYear === 1 ? "1 or earlier (BCE)" : null;

    populateYearSelect(startYearSelect, minYear, maxYear, selectedStartYear, "01-01", minYearLabel);
    populateYearSelect(endYearSelect, minYear, maxYear, selectedEndYear, "12-31");

    // Turn the long year lists into type-to-filter dropdowns instead of
    // plain scrolling selects, which get unwieldy over a multi-century range.
    // Selectize propagates value changes via jQuery's synthetic "change"
    // event, which native addEventListener listeners never see — so the
    // start/end sync below has to be bound through jQuery too.
    [startYearSelect, endYearSelect].forEach((select) => {
        $(select).selectize({
            maxItems: 1,
            allowEmptyOption: true,
            // Selectize renders nothing for the blank "Any" option, which
            // leaves the box looking empty; show "Any" as the placeholder.
            placeholder: "Any",
        });
    });

    // Keep start year <= end year whenever both are chosen
    $(startYearSelect).on("change", () => {
        const startYear = parseInt(startYearSelect.value);
        const endYear = parseInt(endYearSelect.value);
        if (!isNaN(startYear) && !isNaN(endYear) && startYear > endYear) {
            setYearSelectValue(endYearSelect, `${String(startYear).padStart(4, "0")}-12-31`);
        }
        updateResetDateRangeVisibility();
    });
    $(endYearSelect).on("change", () => {
        const startYear = parseInt(startYearSelect.value);
        const endYear = parseInt(endYearSelect.value);
        if (!isNaN(startYear) && !isNaN(endYear) && endYear < startYear) {
            setYearSelectValue(startYearSelect, `${String(endYear).padStart(4, "0")}-01-01`);
        }
        updateResetDateRangeVisibility();
    });

    updateResetDateRangeVisibility();
}

function yearFromParam(param) {
    // "1865-01-01" -> 1865; missing or invalid -> null
    if (!param) return null;
    const year = parseInt(param.split("-")[0]);
    return isNaN(year) ? null : year;
}

function updateResetDateRangeVisibility() {
    if (!resetDateRangeButton || !startYearSelect || !endYearSelect) return;
    // Only offer the shortcut once a year has actually been chosen
    resetDateRangeButton.hidden = !startYearSelect.value && !endYearSelect.value;
}

function resetDateRange() {
    // Clear both dropdowns back to "Any"
    setYearSelectValue(startYearSelect, "", true);
    setYearSelectValue(endYearSelect, "", true);
    form.submit();
}

function setYearSelectValue(select, value, silent = false) {
    // Update a year <select>'s value whether or not selectize has wrapped it.
    // silent skips the "change" event; used right before a form submit so the
    // page does not re-layout (e.g. hide the reset link) just before it reloads.
    if (select.selectize) {
        select.selectize.setValue(value, silent);
    } else {
        select.value = value;
    }
}

function populateYearSelect(select, minYear, maxYear, selectedYear, monthDay, firstYearLabel) {
    select.innerHTML = "";
    const anyOption = document.createElement("option");
    anyOption.value = "";
    anyOption.textContent = "Any";
    anyOption.selected = selectedYear === null;
    select.appendChild(anyOption);
    for (let year = minYear; year <= maxYear; year++) {
        const option = document.createElement("option");
        option.value = `${String(year).padStart(4, "0")}-${monthDay}`;
        option.textContent = year === minYear && firstYearLabel ? firstYearLabel : year;
        if (year === selectedYear) option.selected = true;
        select.appendChild(option);
    }
}

function autoUpdateSort() {
    // when query is empty, disable sort by relevance
    if (textInput.value.trim() == "") {
        disableRelevanceSort();
    // when query is entered, sort by relevance
    } else {
        sortByRelevance();
    }
}
function sortByRelevance() {
    // select and undisable relevance option
    relevanceSortOption.selected = true;
    relevanceSortOption.disabled = false;
    relevanceSortOption.ariaDisabled = false;
    sortElement.value = relevanceSortOption.value;
    // set all other options unselected
    [...sortElement.querySelectorAll("option")]
        .filter((el) => el.value !== "_score")
        .forEach((opt) => {
            opt.selected = false;
        });
}

function disableRelevanceSort() {
    // if relevance sort was selected, set back to default
    if (relevanceSortOption.selected) {
        relevanceSortOption.selected = false;
        defaultSortOption.selected = true;
        sortElement.value = defaultSortOption.value;
    }
    // disable relevance sort
    relevanceSortOption.disabled = true;
    relevanceSortOption.ariaDisabled = true;
}

function resetFilters() {
    // Clear filters and submit the search
    allFilters.forEach((filter) => {
        filter.selectedIndex = -1;
    });
    // start/end year selects go back to "Any", which sends no date filter
    // (absent when the result scope has no dated volumes)
    if (startYearSelect && endYearSelect) {
        setYearSelectValue(startYearSelect, "", true);
        setYearSelectValue(endYearSelect, "", true);
    }
    // "Hide volumes without a published date" is off by default
    if (hideUndatedCheckbox) {
        hideUndatedCheckbox.checked = false;
    }
    form.submit();
}

function handleSort(e) {
    // Submits the form on sort change
    form.submit();
}

function handleAuthorsFilter(e) {
    // Simple "exact match" filter for authors multiselect;
    // hides non-matching entries from the multiselect options
    const term = e.currentTarget.value.toLowerCase();
    const authors = Array.apply(null, authorsMultiselect.options)
    authorsMultiselect.options = authors.filter(opt => opt.value.toLowerCase().includes(term));
    for (let i = 0; i < authorsMultiselect.length; i++) {
        let txt = authorsMultiselect.options[i].text.toLowerCase();
        if (!txt.match(term)) {
            authorsMultiselect.options[i].style.display = 'none';
        } else {
            authorsMultiselect.options[i].style.display = 'block';
        }

    }
}

// Core fix: prevent focus loss
$(document).on('mousedown', '.selectize-dropdown', function(e) {
    e.preventDefault();
});

// initializeSelectize stays the same
function initializeSelectize() {
    $(".custom-search-selectize").each(function () {
        if (!$(this).hasClass("selectized")) {
            $(this).selectize({
                plugins: ["clear_button"],
                placeholder: "Select one or more..."
            });
        }
    });
}

$(function () {
    // 1) Initial setup: your static selects...
    $("#id_collection, #id_author, #id_language").selectize({
        plugins: ["clear_button"],
        placeholder: "Select one or more..."
    });

    // 2) …and any .custom-search-selectize already in the DOM
    initializeSelectize();

    // 3) Watch for dynamically inserted selects
    const observer = new MutationObserver((mutations) => {
        mutations.forEach(mutation => {
            mutation.addedNodes.forEach(node => {
                // only care about element nodes
                if (node.nodeType !== Node.ELEMENT_NODE) return;

                // if the added node *is* a custom-search-selectize, or *contains* one…
                if (node.matches('.custom-search-selectize') ||
                    node.querySelector('.custom-search-selectize')
                ) {
                    initializeSelectize();
                }
            });
        });
    });

    // Scope this to a tighter container if you know where new selects appear;
    // using document.body will catch everything, but you can replace
    // document.body with document.querySelector('#your-results-container')
    observer.observe(document.body, {
        childList: true,
        subtree: true
    });

    // Optional: if at some point you no longer need to observe:
    // observer.disconnect();
});
