import {
  merge_column_config,
  move_key,
  toggle_in,
  reorder_in,
  visibility_from,
  keys_from,
} from "../storage/column_config.js"


describe("merge_column_config", () => {

  it("returns server keys in server order when nothing is stored", () => {
    const merged = merge_column_config([], ["A", "B", "C"])
    expect(merged).toEqual([
      { key: "A", toggle: true },
      { key: "B", toggle: true },
      { key: "C", toggle: true },
    ])
  })

  it("preserves user-chosen order for keys that still exist", () => {
    const stored = [
      { key: "C", toggle: true },
      { key: "A", toggle: false },
      { key: "B", toggle: true },
    ]
    const merged = merge_column_config(stored, ["A", "B", "C"])
    expect(keys_from(merged)).toEqual(["C", "A", "B"])
    expect(visibility_from(merged).A).toBe(false)
  })

  it("auto-appends NEW server keys at the end as visible", () => {
    // Simulates an add-on package that adds column "D" after the
    // user already customised order + visibility for A/B/C.
    const stored = [
      { key: "B", toggle: false },
      { key: "A", toggle: true },
      { key: "C", toggle: true },
    ]
    const merged = merge_column_config(stored, ["A", "B", "C", "D"])
    expect(keys_from(merged)).toEqual(["B", "A", "C", "D"])
    expect(visibility_from(merged).D).toBe(true)
  })

  it("inserts a mid-list new server key at its server slot, not the tail", () => {
    // A dynamically added result-variable column ("growth") that the
    // server slots between "Service" and "Result". The user's stored
    // config only ever knew the static columns, so "growth" is new; it
    // must land in its server slot, not at the far right.
    const stored = [
      { key: "Service", toggle: true },
      { key: "Result", toggle: true },
      { key: "Unit", toggle: true },
    ]
    const server = ["Service", "growth", "Result", "Unit"]
    const merged = merge_column_config(stored, server)
    expect(keys_from(merged)).toEqual(
      ["Service", "growth", "Result", "Unit"])
  })

  it("inserts several new mid-list keys preserving their server order", () => {
    const stored = [
      { key: "Service", toggle: true },
      { key: "Result", toggle: true },
    ]
    const server = ["Service", "growth", "tot", "Result"]
    const merged = merge_column_config(stored, server)
    expect(keys_from(merged)).toEqual(
      ["Service", "growth", "tot", "Result"])
  })

  it("inserts a new leading server key at the front", () => {
    const stored = [{ key: "B", toggle: true }, { key: "C", toggle: true }]
    const merged = merge_column_config(stored, ["A", "B", "C"])
    expect(keys_from(merged)).toEqual(["A", "B", "C"])
  })

  it("anchors a new key to its neighbour even when the user reordered", () => {
    const stored = [
      { key: "Service", toggle: true },
      { key: "Unit", toggle: true },
      { key: "Result", toggle: true },
    ]
    const server = ["Service", "growth", "Result", "Unit"]
    const merged = merge_column_config(stored, server)
    expect(keys_from(merged)).toEqual(
      ["Service", "growth", "Unit", "Result"])
  })

  it("drops stored entries whose keys no longer exist server-side", () => {
    const stored = [
      { key: "A", toggle: true },
      { key: "B", toggle: true },
      { key: "C", toggle: false },
    ]
    const merged = merge_column_config(stored, ["A", "C"])
    expect(keys_from(merged)).toEqual(["A", "C"])
    expect(visibility_from(merged).C).toBe(false)
  })

  it("filters by allowed_keys when provided", () => {
    // The active review_state declares only A and C as allowed.
    const stored = [
      { key: "A", toggle: true },
      { key: "B", toggle: true },
      { key: "C", toggle: true },
    ]
    const merged = merge_column_config(stored, ["A", "B", "C"], ["A", "C"])
    expect(keys_from(merged)).toEqual(["A", "C"])
  })

  it("treats missing toggle as visible", () => {
    const merged = merge_column_config(
      [{ key: "A" }, { key: "B", toggle: false }], ["A", "B"])
    expect(visibility_from(merged)).toEqual({ A: true, B: false })
  })

  it("ignores malformed entries gracefully", () => {
    const stored = [
      null,
      undefined,
      "not an object",
      { toggle: true },             // missing key
      { key: 42, toggle: true },    // non-string key
      { key: "A", toggle: false },
    ]
    const merged = merge_column_config(stored, ["A", "B"])
    expect(keys_from(merged)).toEqual(["A", "B"])
    expect(visibility_from(merged).A).toBe(false)
  })

  it("deduplicates repeated keys in stored config", () => {
    const merged = merge_column_config(
      [{ key: "A" }, { key: "A", toggle: false }], ["A", "B"])
    expect(keys_from(merged)).toEqual(["A", "B"])
    // Earliest occurrence wins (visible default), since dedup keeps
    // the first.
    expect(visibility_from(merged).A).toBe(true)
  })

  it("honors server default toggle from the defaults argument", () => {
    const defaults = {
      A: { toggle: true },
      B: { toggle: false },
      C: {},                   // missing toggle → visible
    }
    const merged = merge_column_config([], ["A", "B", "C"], null, defaults)
    expect(visibility_from(merged)).toEqual({
      A: true, B: false, C: true,
    })
  })

  it("stored toggle still wins over server default", () => {
    const stored = [{ key: "B", toggle: true }]
    const defaults = { A: { toggle: true }, B: { toggle: false } }
    const merged = merge_column_config(stored, ["A", "B"], null, defaults)
    expect(visibility_from(merged)).toEqual({ A: true, B: true })
  })

  describe("integer-like keys (interim keyword \"1\")", () => {
    // Plain objects iterate "1" first, whatever the insertion order.
    const defaults = { Analysis: {}, CPM: {}, "1": {}, Result: {} }
    const server = ["Analysis", "CPM", "1", "Result"]

    it("sanity check: an object would put \"1\" first", () => {
      expect(Object.keys(defaults)[0]).toBe("1")
    })

    it("keeps the server order when nothing is stored", () => {
      const merged = merge_column_config([], server, null, defaults)
      expect(keys_from(merged)).toEqual(server)
    })

    it("inserts \"1\" after its neighbour when a layout is stored", () => {
      // user hid CPM once; "1" is new for this stored layout
      const stored = [
        { key: "Analysis", toggle: true },
        { key: "CPM", toggle: false },
        { key: "Result", toggle: true },
      ]
      const merged = merge_column_config(stored, server, null, defaults)
      expect(keys_from(merged)).toEqual(server)
      expect(visibility_from(merged)).toEqual(
        { Analysis: true, CPM: false, "1": true, Result: true })
    })

    it("anchors \"1\" to its neighbour in a reordered layout", () => {
      const stored = [
        { key: "Result", toggle: true },
        { key: "Analysis", toggle: true },
        { key: "CPM", toggle: true },
      ]
      const merged = merge_column_config(stored, server, null, defaults)
      expect(keys_from(merged)).toEqual(["Result", "Analysis", "CPM", "1"])
    })

    it("keeps several numeric keys in server order", () => {
      const stored = [
        { key: "Analysis", toggle: true },
        { key: "Result", toggle: true },
      ]
      const merged = merge_column_config(
        stored, ["Analysis", "1", "2", "Result"])
      expect(keys_from(merged)).toEqual(["Analysis", "1", "2", "Result"])
    })

    it("preserves the position and visibility of an already stored \"1\"", () => {
      const stored = [
        { key: "Analysis", toggle: true },
        { key: "1", toggle: false },
        { key: "Result", toggle: true },
      ]
      const merged = merge_column_config(stored, server)
      expect(keys_from(merged)).toEqual(["Analysis", "CPM", "1", "Result"])
      expect(visibility_from(merged)["1"]).toBe(false)
    })
  })
})


describe("move_key", () => {

  it("moves a key to land BEFORE the target", () => {
    expect(move_key(["A", "B", "C", "D"], "D", "B", "before"))
      .toEqual(["A", "D", "B", "C"])
  })

  it("moves a key to land AFTER the target", () => {
    expect(move_key(["A", "B", "C", "D"], "A", "C", "after"))
      .toEqual(["B", "C", "A", "D"])
  })

  it("is a no-op when moving onto itself", () => {
    expect(move_key(["A", "B", "C"], "B", "B", "after"))
      .toEqual(["A", "B", "C"])
  })

  it("returns the original list when the target is absent", () => {
    expect(move_key(["A", "B"], "A", "X", "after"))
      .toEqual(["A", "B"])
  })

  it("treats null/undefined position as 'before'", () => {
    // Implementation contract: only "after" inserts after; anything
    // else inserts before. Documenting this so callers do not pass
    // garbage and expect a particular slot.
    expect(move_key(["A", "B", "C"], "C", "B", "weird"))
      .toEqual(["A", "C", "B"])
  })

  it("tolerates an empty keys list", () => {
    expect(move_key([], "A", "B", "after")).toEqual([])
  })
})


describe("toggle_in", () => {

  it("flips the toggle for the matching entry without mutating input", () => {
    const before = [{ key: "A", toggle: true }, { key: "B", toggle: false }]
    const after = toggle_in(before, "A")
    expect(after).toEqual([
      { key: "A", toggle: false },
      { key: "B", toggle: false },
    ])
    expect(before).toEqual([
      { key: "A", toggle: true },
      { key: "B", toggle: false },
    ])
  })

  it("flips a default-visible entry to hidden", () => {
    const after = toggle_in([{ key: "A" }], "A")
    expect(after).toEqual([{ key: "A", toggle: false }])
  })
})


describe("reorder_in", () => {

  it("rearranges entries to match the given key sequence", () => {
    const config = [
      { key: "A", toggle: true },
      { key: "B", toggle: false },
      { key: "C", toggle: true },
    ]
    const reordered = reorder_in(config, ["C", "A", "B"])
    expect(keys_from(reordered)).toEqual(["C", "A", "B"])
    // Toggles travel with their key.
    expect(visibility_from(reordered)).toEqual(
      { A: true, B: false, C: true })
  })

  it("appends entries missing from the order at the end (no data loss)", () => {
    const config = [
      { key: "A", toggle: true },
      { key: "B", toggle: false },
    ]
    const reordered = reorder_in(config, ["B"])
    expect(keys_from(reordered)).toEqual(["B", "A"])
  })
})
