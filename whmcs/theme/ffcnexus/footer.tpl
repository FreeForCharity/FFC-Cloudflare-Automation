                    </div>

                    </div>
                    {if !$inShoppingCart && $secondarySidebar->hasChildren()}
                        <div class="d-lg-none sidebar sidebar-secondary">
                            {include file="$template/includes/sidebar.tpl" sidebar=$secondarySidebar}
                        </div>
                    {/if}
                <div class="clearfix"></div>
            </div>
        </div>
    </section>

    {* Free For Charity footer. Mirrors the footer of https://freeforcharity.org/
       (FFC-IN-freeforcharity.org src/components/footer/index.tsx): Endorsements,
       Quick Links + Policy, Contact Us, bottom bar. Keep the two in step. *}
    <footer id="footer" class="footer ffc-footer">
        <div class="container">
            <div class="row">
                <div class="col-md-6 col-lg-4 ffc-footer-col">
                    <h2>Endorsements</h2>
                    <a aria-label="Free For Charity Candid Seal of Transparency" href="https://app.candid.org/profile/9326392/free-for-charity-46-2471893/?pkId=7232730a-03b5-467f-a82c-443dcd2122ed" target="_blank" rel="noopener noreferrer">
                        <img src="https://widgets.guidestar.org/prod/v1/pdp/transparency-seal/9326392/svg" alt="Candid Seal of Transparency" width="108" height="108" loading="lazy">
                    </a>
                    <a class="ffc-footer-candid" href="https://app.candid.org/profile/9326392/free-for-charity/?pkId=7232730a-03b5-467f-a82c-443dcd2122ed&amp;isActive=true" target="_blank" rel="noopener noreferrer">
                        Direct Candid Profile Link
                    </a>
                    <p class="ffc-footer-ein">Free For Charity EIN: 46-2471893</p>
                    <p><a class="ffc-footer-blue" href="https://freeforcharity.org/charity-profiles/">Our charity profiles on other sites</a></p>
                </div>

                <div class="col-md-6 col-lg-4 ffc-footer-col">
                    <h2>Quick Links</h2>
                    <ul class="ffc-footer-links">
                        <li><a href="https://freeforcharity.org/">Home</a></li>
                        <li><a href="https://freeforcharity.org/about-us/">About Us</a></li>
                        <li><a href="https://freeforcharity.org/donate/">Donate</a></li>
                        <li><a href="https://freeforcharity.org/volunteer/">Volunteer</a></li>
                        <li><a href="https://freeforcharity.org/help-for-charities/">Help For Charities</a></li>
                        <li><a href="https://freeforcharity.org/pre501c3/">Pre-501c3 Onboarding</a></li>
                        <li><a href="https://freeforcharity.org/501c3/">501c3 Onboarding</a></li>
                        <li><a href="{$WEB_ROOT}/login.php">Supported Charity Login</a></li>
                    </ul>

                    <h3>Fund Free Domains for Charities</h3>
                    <p class="ffc-footer-muted">Give a nonprofit a free .org domain &amp; DNS. 100% of your gift reaches the mission (Zeffy charges 0% fees).</p>
                    <a class="btn ffc-btn-accent ffc-footer-donate" href="https://freeforcharity.org/donate/">Donate Free Domains</a>

                    <h2 class="ffc-footer-policy">Free For Charity Policy</h2>
                    <ul class="ffc-footer-links">
                        <li><a href="https://freeforcharity.org/donation-policy/">Donation Policy</a></li>
                        <li><a href="https://freeforcharity.org/free-for-charity-donation-policy/">Free For Charity Donation Policy</a></li>
                        <li><a href="https://freeforcharity.org/privacy-policy/">Free For Charity Privacy Policy</a></li>
                        <li><a href="https://freeforcharity.org/cookie-policy/">Free For Charity Cookie Policy</a></li>
                        <li><a href="https://freeforcharity.org/terms-of-service/">Free For Charity Terms of Service</a></li>
                        <li><a href="https://freeforcharity.org/vulnerability-disclosure-policy/">Free For Charity Vulnerability Disclosure Policy</a></li>
                        <li><a href="https://freeforcharity.org/security-acknowledgements/">Free For Charity Security Acknowledgement</a></li>
                        <li><a href="https://freeforcharity.org/accessibility-statement/">Free For Charity Accessibility Statement</a></li>
                        <li><a href="https://freeforcharity.org/publicity-consent-policy/">Publicity &amp; Story Consent Policy</a></li>
                    </ul>
                </div>

                <div class="col-md-12 col-lg-4 ffc-footer-col">
                    <h2>Contact Us</h2>
                    <div class="ffc-footer-contact">
                        <i class="fas fa-envelope" aria-hidden="true"></i>
                        <div>
                            <p class="ffc-footer-label">E-mail</p>
                            <a href="mailto:clarkemoyer@freeforcharity.org">clarkemoyer@freeforcharity.org</a>
                        </div>
                    </div>
                    <div class="ffc-footer-contact">
                        <i class="fas fa-phone" aria-hidden="true"></i>
                        <div>
                            <p class="ffc-footer-label">Call Us Today</p>
                            <a href="tel:+15202228104">(520) 222-8104</a>
                        </div>
                    </div>
                    <a class="ffc-footer-contact" href="https://www.google.com/maps/search/?api=1&amp;query=4030+Wake+Forrest+Road+Suite+349+Raleigh+NC+27609" target="_blank" rel="noopener noreferrer">
                        <i class="fas fa-map-marker-alt" aria-hidden="true"></i>
                        <div>
                            <p class="ffc-footer-label">Main Address</p>
                            <p>4030 Wake Forrest Road<br>Suite 349 Raleigh North<br>Carolina 27609</p>
                            <span class="sr-only">(opens in Google Maps)</span>
                        </div>
                    </a>
                    <a class="ffc-footer-contact" href="https://www.google.com/maps/place/Free+For+Charity/@40.7768455,-77.8963305,17z/data=!3m1!4b1!4m6!3m5!1s0x89cea944b44a2e01:0x6fc2d6bf09e00a0f!8m2!3d40.7768415!4d-77.8937556!16s%2Fg%2F11vzvbl2d7" target="_blank" rel="noopener noreferrer">
                        <i class="fas fa-map-marker-alt" aria-hidden="true"></i>
                        <div>
                            <p class="ffc-footer-label">PA Office Address</p>
                            <p>301 Science Park Road Suite<br>119 State College PA 16803</p>
                            <span class="sr-only">(opens in Google Maps)</span>
                        </div>
                    </a>
                    <div class="ffc-footer-social">
                        <a href="https://www.facebook.com/freeforcharity" target="_blank" rel="noopener noreferrer" aria-label="Facebook"><i class="fab fa-facebook-f" aria-hidden="true"></i></a>
                        <a href="https://x.com/freeforcharity1" target="_blank" rel="noopener noreferrer" aria-label="X (Twitter)"><i class="fab fa-twitter" aria-hidden="true"></i></a>
                        <a href="https://www.linkedin.com/company/freeforcharity/" target="_blank" rel="noopener noreferrer" aria-label="LinkedIn"><i class="fab fa-linkedin-in" aria-hidden="true"></i></a>
                        <a href="https://github.com/FreeForCharity/FFC-IN-freeforcharity.org" target="_blank" rel="noopener noreferrer" aria-label="GitHub"><i class="fab fa-github" aria-hidden="true"></i></a>
                    </div>
                </div>
            </div>
        </div>

        <div class="ffc-footer-bottom">
            {if $languagechangeenabled && count($locales) > 1 || $currencies}
                <button type="button" class="btn btn-sm btn-outline-light mb-3" data-toggle="modal" data-target="#modalChooseLanguage">
                    {$activeLocale.localisedName} / {$activeCurrency.prefix} {$activeCurrency.code}
                </button>
            {/if}
            <p class="mb-0">
                &copy; {$date_year} All Rights Are Reserved by Free For Charity a US 501c3 Non Profit | A project of
                <a class="ffc-footer-blue" href="https://freeforcharity.org/">https://freeforcharity.org</a>
            </p>
        </div>
    </footer>

    <div id="fullpage-overlay" class="w-hidden">
        <div class="outer-wrapper">
            <div class="inner-wrapper">
                <img src="{$WEB_ROOT}/assets/img/overlay-spinner.svg" alt="">
                <br>
                <span class="msg"></span>
            </div>
        </div>
    </div>

    <div class="modal system-modal fade" id="modalAjax" tabindex="-1" role="dialog" aria-hidden="true">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header">
                    <h5 class="modal-title"></h5>
                    <button type="button" class="close" data-dismiss="modal">
                        <span aria-hidden="true">&times;</span>
                        <span class="sr-only">{lang key='close'}</span>
                    </button>
                </div>
                <div class="modal-body">
                    {lang key='loading'}
                </div>
                <div class="modal-footer">
                    <div class="float-left loader">
                        <i class="fas fa-circle-notch fa-spin"></i>
                        {lang key='loading'}
                    </div>
                    <button type="button" class="btn btn-default" data-dismiss="modal">
                        {lang key='close'}
                    </button>
                    <button type="button" class="btn btn-primary modal-submit">
                        {lang key='submit'}
                    </button>
                </div>
            </div>
        </div>
    </div>

    <form method="get" action="{$currentpagelinkback}">
        <div class="modal modal-localisation" id="modalChooseLanguage" tabindex="-1" role="dialog">
            <div class="modal-dialog modal-lg" role="document">
                <div class="modal-content">
                    <div class="modal-body">
                        <button type="button" class="close text-light" data-dismiss="modal" aria-label="Close">
                            <span aria-hidden="true">&times;</span>
                        </button>

                        {if $languagechangeenabled && count($locales) > 1}
                            <h5 class="h5 pt-5 pb-3">{lang key='chooselanguage'}</h5>
                            <div class="row item-selector">
                                <input type="hidden" name="language" data-current="{$language}" value="{$language}" />
                                {foreach $locales as $locale}
                                    <div class="col-4">
                                        <a href="#" class="item{if $language == $locale.language} active{/if}" data-value="{$locale.language}">
                                            {$locale.localisedName}
                                        </a>
                                    </div>
                                {/foreach}
                            </div>
                        {/if}
                        {if !$loggedin && $currencies}
                            <p class="h5 pt-5 pb-3">{lang key='choosecurrency'}</p>
                            <div class="row item-selector">
                                <input type="hidden" name="currency" data-current="{$activeCurrency.id}" value="">
                                {foreach $currencies as $selectCurrency}
                                    <div class="col-4">
                                        <a href="#" class="item{if $activeCurrency.id == $selectCurrency.id} active{/if}" data-value="{$selectCurrency.id}">
                                            {$selectCurrency.prefix} {$selectCurrency.code}
                                        </a>
                                    </div>
                                {/foreach}
                            </div>
                        {/if}
                    </div>
                    <div class="modal-footer">
                        <button type="submit" class="btn btn-default">{lang key='apply'}</button>
                    </div>
                </div>
            </div>
        </div>
    </form>

    {if !$loggedin && $adminLoggedIn}
        <a href="{$WEB_ROOT}/logout.php?returntoadmin=1" class="btn btn-return-to-admin" data-toggle="tooltip" data-placement="bottom" title="{if $adminMasqueradingAsClient}{lang key='adminmasqueradingasclient'} {lang key='logoutandreturntoadminarea'}{else}{lang key='adminloggedin'} {lang key='returntoadminarea'}{/if}">
            <i class="fas fa-redo-alt"></i>
            <span class="d-none d-md-inline-block">{lang key="admin.returnToAdmin"}</span>
        </a>
    {/if}

    {include file="$template/includes/generate-password.tpl"}

    {$footeroutput}

{* Intake-funnel counter (issue FFC-Cloudflare-Automation#684): counts order-form
   views vs completions via a consent-free beacon — daily counters only, no
   cookies or identifiers. Endpoint: freeforcharity.org/api/funnel-beacon.php *}
{literal}<script>
(function () {
  if (!navigator.sendBeacon || location.pathname.indexOf('/cart.php') === -1) return;
  var q = new URLSearchParams(location.search);
  var a = q.get('a');
  if (a === 'add' && /^[0-9]{1,4}$/.test(q.get('pid') || '')) {
    navigator.sendBeacon('/api/funnel-beacon.php?s=view&p=' + q.get('pid'));
  } else if (a === 'complete') {
    navigator.sendBeacon('/api/funnel-beacon.php?s=complete');
  }
})();
</script>{/literal}
</body>
</html>
