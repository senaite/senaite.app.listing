# -*- coding: utf-8 -*-
#
# This file is part of SENAITE.APP.LISTING.
#
# SENAITE.APP.LISTING is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by the Free
# Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright 2018-2025 by it's authors.
# Some rights reserved, see README and LICENSE.

import copy
import inspect
import json

import six
from AccessControl.Permissions import view as View
from bika.lims import api
from bika.lims import senaiteMessageFactory as _
from bika.lims.api.security import check_permission
from bika.lims.browser import BrowserView
from plone.memoize import view
from Products.Archetypes.event import ObjectEditedEvent
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.app.listing.decorators import inject_runtime
from senaite.app.listing.decorators import returns_safe_json
from senaite.app.listing.decorators import set_application_json_header
from senaite.app.listing.decorators import translate
from senaite.app.listing.interfaces import IAjaxListingView
from senaite.app.listing.interfaces import IChildFolderItems
from senaite.app.listing.interfaces import IListingTransitions
from senaite.app.listing.interfaces import IListingWorkflowTransition
from senaite.app.listing.interfaces import ITransposedListingView
from senaite.core.decorators import readonly_transaction
from senaite.core.i18n import translate as t
from senaite.core.interfaces import IDataManager
from senaite.core.registry import get_registry_record
from six.moves.urllib.parse import urlencode
from zope import event
from zope.component import getMultiAdapter
from zope.component import queryAdapter
from zope.component import queryMultiAdapter
from zope.interface import implementer
from zope.publisher.interfaces import IPublishTraverse


@implementer(IAjaxListingView, IPublishTraverse)
class AjaxListingView(BrowserView):
    """Mixin Class for the ajax enabled listing table

    The main purpose of this class is to provide a JSON API endpoint for the
    ReactJS based listing table.
    """

    # Mapping for indexes that need different filter indexes
    # Format: {sort_index: (filter_index, filter_attr)}
    # - filter_index: The catalog index to query (e.g., FieldIndex)
    # - filter_attr: The brain attribute to extract values from
    # Note: Use FieldIndex (title) not ZCTextIndex (Title) for exact matching
    FILTER_INDEX_MAPPING = {
        "sortable_title": ("title", "Title"),
        "getSortableTitle": ("title", "Title"),
        "sortable_id": ("getId", "getId"),
    }
    contents_table_template = ViewPageTemplateFile(
        "templates/contents_table.pt")
    contents_table_template_view = ViewPageTemplateFile(
        "templates/contents_table_view.pt")

    def __init__(self, context, request):
        super(AjaxListingView, self).__init__(context, request)
        self.traverse_subpath = []

    def ajax_contents_table(self, *args, **kwargs):
        """Render the ReactJS enabled contents table template
        """
        return self.contents_table_template()

    def contents_table_view(self, *args, **kwargs):
        """Render contents table in 'view' mode
        """
        return self.contents_table_template_view()

    def publishTraverse(self, request, name):
        """Called before __call__ for each path name and allows to dispatch
        subpaths to methods
        """
        self.traverse_subpath.append(name)
        return self

    def handle_subpath(self, prefix="ajax_"):
        """Dispatch the subpath to a method prefixed with the given prefix

        N.B. Only the first subpath element will be dispatched to a method and
             the rest will be passed as arguments to this method
        """
        if len(self.traverse_subpath) < 1:
            return {}

        # check if the method exists
        func_arg = self.traverse_subpath[0]
        func_name = "{}{}".format(prefix, func_arg)
        func = getattr(self, func_name, None)
        if func is None:
            raise NameError("Invalid function name")

        # Additional provided path segments after the function name are handled
        # as positional arguments
        args = self.traverse_subpath[1:]

        # check mandatory arguments
        func_sig = inspect.getargspec(func)
        # positional arguments after `self` argument
        required_args = func_sig.args[1:]

        if len(args) < len(required_args):
            raise ValueError("Wrong signature, please use '{}/{}'"
                             .format(func_arg, "/".join(required_args)))
        return func(*args)

    def get_json(self, encoding="utf8"):
        """Extracts the JSON from the request
        """
        body = self.request.get("BODY", "{}")

        def encode_hook(pairs):
            """This hook is called for dicitionaries on JSON deserialization

            It is used to encode unicode strings with the given encoding,
            because ZCatalogs have sometimes issues with unicode queries.
            """
            new_pairs = []
            for key, value in pairs.iteritems():
                # Encode the key
                if isinstance(key, six.string_types):
                    key = key.encode(encoding)
                # Encode the value
                if isinstance(value, six.string_types):
                    value = value.encode(encoding)
                new_pairs.append((key, value))
            return dict(new_pairs)

        return json.loads(body, object_hook=encode_hook)

    def json_message(self, message, status=500, level="error", **kw):
        """Set a JSON message object and a status to the response
        """
        self.request.response.setStatus(status)
        result = {
            "message": message,
            "status": status,
            "level": level,
        }
        result.update(kw)
        return result

    @view.memoize
    @translate
    def get_columns(self):
        """Returns the `columns` dictionary of the view

        Enriches columns with index type information for filtering
        """
        columns = copy.deepcopy(self.columns)
        catalog = self.get_catalog()
        catalog_indexes = catalog.indexes()

        for key, column in columns.items():
            index_name = column.get("index") or key
            if index_name and index_name in catalog_indexes:
                index = catalog.Indexes.get(index_name)
                column["index"] = index_name
                column["index_type"] = index.__class__.__name__
            else:
                column["index_type"] = None

        return columns

    @translate
    def get_review_states(self):
        """Returns the `review_states` list of the view
        """
        return self.review_states

    def to_form_data(self, data):
        """Prefix all data keys with `self.form_id`

        This is needed to inject the POST Body to the request form data, so
        that the `BikaListingView.folderitems` finds them.
        """
        out = {}
        for key, value in data.iteritems():
            if not key.startswith(self.form_id):
                k = "{}_{}".format(self.form_id, key)
            out[k] = value
        return out

    def get_api_url(self):
        """Calculate the API URL of this view
        """
        url = self.context.absolute_url()
        view_name = self.__name__
        return "{}/{}".format(url, view_name)

    def get_transitions_for(self, obj):
        """Get the allowed transitions for the given object
        """
        return api.get_transitions_for(obj)

    def get_allowed_transitions_for(self, uids):
        """Retrieves all transitions from the given UIDs and calculate the
        ones which have all in common (intersection).
        """
        # Nothing to do
        if not uids:
            return []

        # Get listing adapter to get possible transitions
        transitions_adapter = getMultiAdapter(
            (self, self.context, self.request), IListingTransitions)

        return transitions_adapter.get_transitions(uids)

    def get_category_uid(self, brain_or_object, accessor="getCategoryUID"):
        """Get the category UID from the brain or object

        This will be used to speed up the listing by categories
        """
        attr = getattr(brain_or_object, accessor, None)
        if attr is None:
            return ""
        if callable(attr):
            return attr()
        return attr

    @returns_safe_json
    def ajax_review_states(self):
        """Returns the `review_states` list of the view as JSON
        """
        return self.get_review_states()

    @returns_safe_json
    def ajax_columns(self):
        """Returns the `columns` dictionary of the view as JSON
        """
        return self.get_columns()

    @returns_safe_json
    def ajax_show_column_toggles(self):
        """Returns the boolean value of the show_column_toggles attribute
        """
        return self.show_column_toggles

    def get_fetch_transitions_on_select(self):
        """Returns whether the possible workflow transitions should be fetched
        automatically when items get selected in the listing.

        A per-listing value (`fetch_transitions_on_select` attribute) takes
        precedence. If it is left as `None`, the global default stored in the
        `listing_fetch_transitions_on_select` registry record is used.
        """
        override = getattr(self, "fetch_transitions_on_select", None)
        if override is not None:
            return override
        return get_registry_record("listing_fetch_transitions_on_select", True)

    @view.memoize
    @returns_safe_json
    def ajax_transitions_enabled(self):
        """Returns if transitions should be submitted via ajax
        """
        return get_registry_record("listing_enable_ajax_transitions", False)

    @view.memoize
    @returns_safe_json
    def ajax_transitions_list(self):
        """Returns a list of active transitions
        """
        return get_registry_record("listing_active_ajax_transitions", [])

    @translate
    def get_folderitems(self):
        """This method calls the folderitems method
        """
        # workaround for `pagesize` handling
        pagesize = self.get_pagesize()
        self.pagesize = pagesize

        # get the folderitems
        self.update()
        self.before_render()

        return self.folderitems()

    def get_selected_uids(self, folderitems, uids_to_keep=None):
        """Lookup selected UIDs from the folderitems
        """
        selected_uids = []
        if uids_to_keep:
            selected_uids = uids_to_keep

        for folderitem in folderitems:
            uid = folderitem.get("uid")
            if uid in selected_uids:
                continue
            if folderitem.get("selected", False):
                selected_uids.append(folderitem.get("uid"))
        return selected_uids

    def get_listing_config(self):
        """Get the configuration settings of the current listing view
        """

        config = {
            "form_id": self.form_id,
            "form_name": self.get_form_name(),
            "review_states": self.get_review_states(),
            "columns": self.get_columns(),
            "content_filter": self.contentFilter,
            "allow_edit": self.allow_edit,
            "api_url": self.get_api_url(),
            "catalog": self.catalog,
            "catalog_indexes": self.get_catalog_indexes(),
            "catalog_columns": self.get_metadata_columns(),
            "categories": self.categories,
            "default_review_state": self.default_review_state,
            "expand_all_categories": self.expand_all_categories,
            "limit_from": self.limit_from,
            "pagesize": self.pagesize,
            "post_action": self.getPOSTAction(),
            "review_state": self.review_state.get("id", self.default_review_state),
            "select_checkbox_name": self.select_checkbox_name,
            "show_categories": self.show_categories,
            "show_column_toggles": self.show_column_toggles,
            "show_more": self.show_more,
            "show_select_all_checkbox": self.show_select_all_checkbox,
            "show_select_column": self.show_select_column,
            "show_table_footer": self.show_table_footer,
            "show_workflow_action_buttons": self.show_workflow_action_buttons,
            "sort_on": self.get_sort_on(),
            "manual_sort_on": self.manual_sort_on,
            "sort_order": self.get_sort_order(),
            "sortable_columns": self.get_sortable_columns(),
            "show_search": self.show_search,
            "fetch_transitions_on_select": self.get_fetch_transitions_on_select(),
            "view_context_state": api.get_workflow_status_of(self.context),
            "allow_row_reorder": self.allow_row_reorder,
            "transposed": ITransposedListingView.providedBy(self),
        }

        return config

    def get_sortable_columns(self):
        """Return sortable columns

        Sortable columns have either an index or a metadata column

        :returns: list of sortable columns
        """
        # filter out any columns which are explicitly set to False
        columns = filter(lambda item: item[1].get("sortable", True),
                         self.columns.items())
        return map(lambda item: item[0], columns)

    def can_view(self, uid):
        """Checks if the current user is allowed to view the object

        :param uid: UID of the object
        :returns: True if the object exists and the user is allowed to view it
        """
        obj = api.get_object_by_uid(uid, default=None)
        if obj is None:
            return False
        return check_permission(View, obj)

    def set_field(self, obj, name, value):
        """Set the value

        :returns: List of updated/changed objects
        """

        # query the datamanager
        datamanager = queryAdapter(obj, interface=IDataManager)
        if datamanager is None:
            return []

        # set the value with the datamanager
        updated_objects = datamanager.set(name, value)

        # reindex the objects
        map(lambda obj: obj.reindexObject(), updated_objects)

        return updated_objects

    @readonly_transaction
    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_folderitems(self):
        """Calls the `folderitems` method of the view and returns it as JSON

        1. Extract the HTTP POST payload from the request
        2. Convert the payload to HTTP form data and inject it to the request
        3. Call the `folderitems` method
        4. Prepare a data structure for the ReactJS listing app
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        # Fake a HTTP GET request with parameters, so that the `bika_listing`
        # view handles them correctly.
        form_data = self.to_form_data(payload)

        # this serves `request.form.get` calls
        self.request.form.update(form_data)

        # this serves `request.get` calls
        self.request.other.update(form_data)

        # generate a query string from the form data
        query_string = urlencode(form_data)

        # get the folder items
        folderitems = self.get_folderitems()

        # Process selected UIDs and their allowed transitions
        uids_to_keep = payload.get("selected_uids")
        selected_uids = self.get_selected_uids(folderitems, uids_to_keep)
        transitions = self.get_allowed_transitions_for(selected_uids)

        # get the view config
        config = self.get_listing_config()

        # prepare the response object
        data = {
            "count": len(folderitems),
            "folderitems": folderitems,
            "query_string": query_string,
            "selected_uids": selected_uids,
            "total": self.total,
            "transitions": transitions,
        }

        # update the config
        data.update(config)

        return data

    @readonly_transaction
    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_transitions(self):
        """Returns a list of possible transitions
        """
        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        # Get the selected UIDs
        uids = payload.get("selected_uids", [])

        # ----------------------------------8<---------------------------------
        # XXX Temporary (cut out as soon as possible)
        #
        # Some listings inject custom transitions before rendering the
        # folderitems, e.g. the worksheets folder listing view.
        # This can be removed as soon as all the relevant permission checks are
        # done on the object only and not by manual role checking in the view.

        # Fake a HTTP GET request with parameters, so that the `bika_listing`
        # view handles them correctly.
        form_data = self.to_form_data(payload)

        # this serves `request.form.get` calls
        self.request.form.update(form_data)

        # this serves `request.get` calls
        self.request.other.update(form_data)

        # Call the update and before_render hook, because these might modify
        # the allowed and custom transitions (and columns probably as well)
        self.update()
        self.before_render()
        # ----------------------------------8<---------------------------------

        # get the allowed transitions
        transitions = self.get_allowed_transitions_for(uids)

        # prepare the response object
        data = {
            "transitions": transitions,
        }

        return data

    @readonly_transaction
    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_get_children(self):
        """Get the children of a folderitem

        Required POST JSON Payload:

        :uid: UID of the parent folderitem
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        # extract the parent UID
        parent_uid = payload.get("parent_uid")
        child_uids = payload.get("child_uids", [])

        # get the child folderitems adapter
        adapter = getMultiAdapter(
            (self, self.context, self.request), IChildFolderItems)
        # fetch the child folderitems from the adapter
        children = adapter.get_children(parent_uid, child_uids=child_uids)
        # ensure the children have a reference to the parent
        for child in children:
            child["parent"] = parent_uid
        # prepare the response object
        data = {
            "children": children
        }
        return data

    @readonly_transaction
    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_query_folderitems(self):
        """Get folderitems with a catalog query

        Required POST JSON Payload:

        :query: Catalog query to use
        :type query: dictionary
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        # extract the catalog query
        query = payload.get("query", {})

        valid_catalog_indexes = self.get_catalog_indexes()

        # sanity check
        for key, value in query.iteritems():
            if key not in valid_catalog_indexes:
                return self.json_message(
                    "{} is not a valid catalog index".format(key), 400)

        # set the content filter
        self.contentFilter = query

        # get the folderitems
        folderitems = self.get_folderitems()

        # prepare the response object
        data = {
            "count": len(folderitems),
            "folderitems": folderitems,
        }

        return data

    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_do_action_for(self):
        """Transition multiple objects

        The POST Payload needs to provide the following data:

        :uids: A list of UIDs to transition
        :transition: The transition to perform
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        required = ["uids", "transition", "chained_uids"]
        if not all(map(lambda k: k in payload, required)):
            return self.json_message("Payload needs to provide the keys {}"
                                     .format(", ".join(required)), status=400)

        uids = payload.get("uids")
        chained_uids = payload.get("chained_uids")
        transition = payload.get("transition")

        if not all(map(self.can_view, uids)):
            return self.json_message(
                "Not allowed to transition these objects", status=403)

        errors = {}
        redirects = {}
        affected_uids = set(uids)
        failed_transitions = 0

        for uid in uids:
            obj = api.get_object_by_uid(uid)

            # try named workflow transition adapter first
            adapter = queryMultiAdapter(
                (self, obj, self.request),
                interface=IListingWorkflowTransition,
                name=transition)
            if adapter is None:
                # get generic workflow transition adapter
                adapter = getMultiAdapter(
                    (self, obj, self.request),
                    interface=IListingWorkflowTransition)

            # execute the transition
            adapter.do_transition(transition,
                                  chained_uids=chained_uids,
                                  failed_transitions=failed_transitions)

            # collect errors
            if adapter.failed:
                failed_transitions += 1
                errors[uid] = adapter.get_error()

            # collect redirects
            redirect = adapter.get_redirect_url()
            if redirect:
                redirects[uid] = redirect

            # update affected uids
            affected_uids.update(adapter.get_uids())

        # fetch updated folderitems
        affected_uids = list(affected_uids)
        self.contentFilter["UID"] = affected_uids
        folderitems = self.get_folderitems()

        # prepare the response object
        data = {
            "count": len(folderitems),
            "uids": affected_uids,
            "folderitems": folderitems,
            "errors": errors,
            "redirects": redirects,
        }

        return data

    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_set_fields(self):
        """Set multiple fields

        The POST Payload needs to provide the following data:

        :save_queue: A mapping of {UID: {fieldname: fieldvalue, ...}}
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        required = ["save_queue"]
        if not all(map(lambda k: k in payload, required)):
            return self.json_message("Payload needs to provide the keys {}"
                                     .format(", ".join(required)), status=400)

        save_queue = payload.get("save_queue")

        # refuse the whole queue before anything is saved
        if not all(map(self.can_view, save_queue.keys())):
            return self.json_message(
                "Not allowed to update these objects", status=403)

        updated_objects = set()
        for uid, data in save_queue.iteritems():
            # get the object
            obj = api.get_object_by_uid(uid)

            # update the fields
            for name, value in data.iteritems():
                updated_objects.update(self.set_field(obj, name, value))

        if not updated_objects:
            return self.json_message("Failed to set field of save queue '{}'"
                                     .format(save_queue), 500)

        # notify object edited
        map(self.notify_edited, updated_objects)

        # get the updated folderitems
        updated_uids = map(api.get_uid, updated_objects)
        self.contentFilter["UID"] = updated_uids
        folderitems = self.get_folderitems()

        # prepare the response object
        data = {
            "count": len(folderitems),
            "uids": updated_uids,
            "folderitems": folderitems,
        }

        return data

    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_on_change(self):
        """Callback for changes in the listing

        The POST Payload needs to provide the following data:
        """

        # Get the HTTP POST JSON Payload
        payload = self.get_json()

        required = ["handler", "data"]
        if not all(map(lambda k: k in payload, required)):
            return self.json_message("Payload needs to provide the keys {}"
                                     .format(", ".join(required)), status=400)

        handler = payload.get("handler")
        data = payload.get("data")

        method = getattr(self, handler, None)
        if method is None:
            return self.json_message("Method '{}' not defined in class '{}'"
                                     .format(handler, self.__class__.__name__),
                                     status=400)

        folderitems = method(**data)
        if not isinstance(folderitems, (dict, list)):
            return {}
        if isinstance(folderitems, dict):
            folderitems = [folderitems]

        # prepare the response object
        data = {
            "count": len(folderitems),
            "folderitems": folderitems,
        }

        return data

    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_listing_config(self):
        """Returns the config of the listing
        """
        return self.get_listing_config()

    @readonly_transaction
    @set_application_json_header
    @returns_safe_json
    @inject_runtime
    def ajax_get_index_values(self):
        """Get unique values for a catalog index

        Queries the catalog with the listing's contentFilter and extracts
        unique values for the specified column. This ensures only relevant
        values for the current listing context are returned.

        Required POST JSON Payload:
        :column_key: The column key to get index values for

        Column definition supports:
        :index: The catalog index for sorting
        :filter_index: Override index for filtering (optional)
        :filter_attr: Brain attribute to extract values from (optional)
        """
        # Get the HTTP POST JSON Payload
        payload = self.get_json()
        column_key = payload.get("column_key")

        if not column_key:
            return self.json_message(
                "column_key is required", status=400)

        # Get the column definition
        column = self.columns.get(column_key, {})

        # Get the filter index (or fall back to sort index)
        orig_index = column.get("index") or column_key
        filter_index = column.get("filter_index")

        # Apply default mapping for common indexes like sortable_title -> title
        if not filter_index and orig_index in self.FILTER_INDEX_MAPPING:
            filter_index = self.FILTER_INDEX_MAPPING[orig_index][0]

        filter_index = filter_index or orig_index

        if not filter_index:
            return {"values": [], "index_type": None}

        catalog = self.get_catalog()
        catalog_indexes = catalog.indexes()

        if filter_index not in catalog_indexes:
            return {"values": [], "index_type": None}

        # Get the index
        index = catalog.Indexes.get(filter_index)
        index_type = index.__class__.__name__

        values = []

        # Get unique values based on index type
        if index_type == "BooleanIndex":
            values = [
                {"value": "true", "title": t(_("Yes"))},
                {"value": "false", "title": t(_("No"))},
            ]
        elif index_type in ("DateIndex", "DateRecurringIndex"):
            # Date indexes - no predefined values, frontend uses date picker
            pass
        else:
            # Query catalog with contentFilter to get relevant values only
            values = self.get_unique_column_values(column_key, column)

        return {
            "values": values,
            "index_type": index_type,
            "index_name": filter_index,
        }

    def get_unique_column_values(self, column_key, column):
        """Extract unique values for a column from catalog brains

        Uses the listing's contentFilter to query only relevant items.

        :param column_key: The column key
        :param column: The column definition dict
        :returns: List of {value, title} dicts
        """
        # Build base query from contentFilter
        query = copy.deepcopy(self.contentFilter)

        # Add review_state filter if applicable
        if self.review_state:
            for k, v in self.review_state.get("contentFilter", {}).items():
                query[k] = v

        # Apply OTHER active column filters so the returned values reflect
        # the rows the user actually sees. Exclude the column we are
        # computing values for, otherwise the user would only ever see the
        # value they already picked.
        query = self.apply_column_filters(query, exclude=[column_key])

        # Determine which index and attribute to use
        # Priority: explicit column config > default mapping > column index
        orig_index = column.get("index")
        filter_index = column.get("filter_index")
        filter_attr = column.get("filter_attr")

        # Apply default mapping for common indexes like sortable_title -> title
        if not filter_index and not filter_attr and orig_index \
           in self.FILTER_INDEX_MAPPING:
            mapping = self.FILTER_INDEX_MAPPING[orig_index]
            filter_index = mapping[0]
            filter_attr = mapping[1]

        # Fall back to original index if no mapping
        filter_index = filter_index or orig_index
        attr_name = filter_attr or filter_index or column_key

        catalog = self.get_catalog()
        metadata_columns = catalog.schema()

        # Check if the attribute is available as metadata
        if attr_name not in metadata_columns:
            # Fall back to using index.uniqueValues() if available
            # Note: ZCTextIndex raises NotImplementedError for uniqueValues()
            index = catalog.Indexes.get(filter_index)
            if hasattr(index, "uniqueValues"):
                try:
                    unique_vals = list(index.uniqueValues())
                    unique_vals = sorted([v for v in unique_vals
                                          if v is not None and v != ""])
                    return [{"value": v, "title": api.safe_unicode(v)}
                            for v in unique_vals]
                except NotImplementedError:
                    pass
            return []

        # Query catalog and extract unique values from brains
        try:
            brains = catalog(query)
        except Exception:
            return []

        unique_values = set()
        for brain in brains:
            try:
                value = getattr(brain, attr_name, None)
                if value is None or value == "":
                    continue
                # Handle callable attributes
                if callable(value):
                    value = value()
                # Multi-valued metadata (e.g. KeywordIndex columns) holds a
                # sequence per brain; expand it into its individual values
                # so each one becomes a selectable filter option.
                if isinstance(value, (list, tuple, set)):
                    unique_values.update(
                        v for v in value if v not in (None, ""))
                else:
                    unique_values.add(value)
            except Exception:
                continue

        # Sort and convert to list of dicts
        sorted_values = sorted(unique_values)
        return [{"value": v, "title": api.safe_unicode(v)}
                for v in sorted_values]

    def notify_edited(self, obj):
        """Notify object edited event
        """
        event.notify(ObjectEditedEvent(obj))
