{* Free For Charity hub landing page.
   Goal: a visitor to /hub sees one way in (log in) and the two applications. *}
<section class="ffc-hero text-center">
    <h1 class="ffc-hero-title">Free For Charity Hub</h1>
    <p class="ffc-hero-lead">
        Free websites, domains and email for nonprofits. Log in to manage your
        account, or start an application below.
    </p>
    {if $loggedin}
        <a href="{$WEB_ROOT}/clientarea.php" class="btn btn-lg ffc-btn-accent">
            <i class="fas fa-user-circle" aria-hidden="true"></i> Go to my account
        </a>
    {else}
        <a href="{$WEB_ROOT}/login.php" class="btn btn-lg ffc-btn-accent">
            <i class="fas fa-sign-in-alt" aria-hidden="true"></i> Log in
        </a>
    {/if}
</section>

<h2 class="text-center ffc-section-title">Apply to Free For Charity</h2>

<div class="row ffc-apps">
    <div class="col-md-6 mb-4">
        <div class="card ffc-app-card h-100">
            <div class="card-body d-flex flex-column">
                <span class="ffc-app-tag">Already a 501(c)(3)</span>
                <h3 class="card-title">501(c)(3) Charity Application</h3>
                <p class="card-text flex-grow-1">
                    For nonprofits that already hold IRS 501(c)(3) status.
                </p>
                <a href="{$WEB_ROOT}/store/ffc-consulting/free-for-charity-501c3-onboarding-ffc-nonprofit-charity-onboarding"
                   class="btn btn-primary btn-block">Start the 501(c)(3) application</a>
            </div>
        </div>
    </div>
    <div class="col-md-6 mb-4">
        <div class="card ffc-app-card h-100">
            <div class="card-body d-flex flex-column">
                <span class="ffc-app-tag">Not yet a 501(c)(3)</span>
                <h3 class="card-title">Pre-501(c)(3) Application</h3>
                <p class="card-text flex-grow-1">
                    For new nonprofits that are still working toward 501(c)(3) status.
                </p>
                <a href="{$WEB_ROOT}/store/ffc-consulting/nonprofit-charity-onboarding"
                   class="btn btn-outline-primary btn-block">Start the pre-501(c)(3) application</a>
            </div>
        </div>
    </div>
</div>

<p class="text-center ffc-help">
    Need help? <a href="{routePath('knowledgebase-index')}">Read the knowledgebase</a>
    or <a href="{$WEB_ROOT}/submitticket.php">open a ticket</a>.
</p>
