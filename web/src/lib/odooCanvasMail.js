(() => {
    // Only the record store is simulated. Chatter, its toolbar, and Thread all
    // run the components shipped by mail, with an empty local discussion.
    function fixtureMail(native) {
        const threads = new Map();
        return {
            self: { id: 1, name: "本地预览" },
            discussDropdownMenuClass: () => "",
            Thread: {
                insert({ model, id }) {
                    const localId = model + ":" + id;
                    if (!threads.has(localId)) {
                        threads.set(localId, {
                            id, model, localId, displayName: native.records[model]?.find(row => row.id === id)?.display_name,
                            isEmpty: true, isLoaded: true, areAttachmentsLoaded: true, hasReadAccess: true,
                            canPostMessage: true, followersCount: 0,
                            messages: [], phantomMessages: [], attachmentsInWebClientView: [], attachments: [], activities: [],
                            suggestedRecipients: [], scheduledMessages: [], partner_fields: [], composer: {},
                            eq(record) { return record?.localId === localId; },
                            notEq(record) { return !this.eq(record); },
                            async fetchThreadData() {}, async fetchMoreMessages() {}, async fetchNewMessages() {}, markAsRead() {},
                        });
                    }
                    return threads.get(localId);
                },
            },
            // The thread is fully loaded at construction and never receives bus updates.
            onChange() { return () => {}; },
        };
    }
    window.plotlinePrepareChatter = (env, native, use) => {
        for (const name of ["chatter_patch", "form_arch_parser", "form_compiler", "form_renderer"]) use("@mail/chatter/web/" + name);
        const store = fixtureMail(native);
        use("@mail/core/common/record").Record.store = store;
        env.services["mail.store"] = store;
        env.services["mail.popout"] = { externalWindow: null, reset() {} };
        env.services["mail.attachment_upload"] = { async upload() {}, async unlink() {} };
    };
})();
